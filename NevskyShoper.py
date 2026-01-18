#!/usr/bin/env python3
"""
Telegram Auto-Shop Bot с интеграцией Crypto Bot (@send)
"""

import asyncio
import logging
import json
import sqlite3
from datetime import datetime
from typing import Dict, List, Optional, Any
from enum import Enum
import aiohttp
from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import Command, CommandStart, StateFilter
from aiogram.types import (
    InlineKeyboardMarkup, 
    InlineKeyboardButton, 
    CallbackQuery,
    Message,
    WebAppInfo,
    ReplyKeyboardRemove
)
from aiogram.utils.keyboard import InlineKeyboardBuilder
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.enums import ParseMode
from aiogram.client.default import DefaultBotProperties

# ========== КОНФИГУРАЦИЯ ==========
BOT_TOKEN = "8426210415:AAFdAxRXB5BaWnhTpeDQx1R1wMgefM2BlFI"  # Замени на токен своего бота
ADMIN_IDS = [5459547413]  # ID администраторов
CRYPTO_BOT_TOKEN = "509179:AAHycIbTUPLk87WcaOiTFob9mvNQ3FmEZT6"  # Токен от @CryptoBot
SUPPORT_USERNAME = "@cloudfo"  # Поддержка
DATABASE_FILE = "autoshop.db"

# ========== НАСТРОЙКА ЛОГГИРОВАНИЯ ==========
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

# ========== ИНИЦИАЛИЗАЦИЯ ==========
bot = Bot(token=BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
storage = MemoryStorage()
dp = Dispatcher(storage=storage)

# ========== БАЗА ДАННЫХ ==========
class Database:
    def __init__(self):
        self.conn = sqlite3.connect(DATABASE_FILE, check_same_thread=False)
        self.init_db()
    
    def init_db(self):
        """Инициализация таблиц базы данных"""
        cursor = self.conn.cursor()
        
        # Пользователи
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                username TEXT,
                first_name TEXT,
                balance REAL DEFAULT 0.0,
                total_spent REAL DEFAULT 0.0,
                registration_date TEXT,
                last_activity TEXT,
                is_admin BOOLEAN DEFAULT 0
            )
        ''')
        
        # Категории (админ будет добавлять сам)
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS categories (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT UNIQUE NOT NULL,
                description TEXT,
                is_active BOOLEAN DEFAULT 1,
                sort_order INTEGER DEFAULT 0
            )
        ''')
        
        # Товары
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS products (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                description TEXT,
                price REAL NOT NULL,
                category_id INTEGER,
                stock INTEGER DEFAULT 0,
                is_active BOOLEAN DEFAULT 1,
                created_at TEXT,
                image_url TEXT,
                FOREIGN KEY (category_id) REFERENCES categories(id)
            )
        ''')
        
        # Заказы
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS orders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                product_id INTEGER NOT NULL,
                quantity INTEGER DEFAULT 1,
                total_price REAL NOT NULL,
                status TEXT DEFAULT 'pending',
                created_at TEXT,
                completed_at TEXT,
                invoice_id TEXT,
                FOREIGN KEY (user_id) REFERENCES users(user_id),
                FOREIGN KEY (product_id) REFERENCES products(id)
            )
        ''')
        
        # Пополнения через Crypto Bot
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS deposits (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                amount REAL NOT NULL,
                currency TEXT DEFAULT 'USDT',
                invoice_id TEXT UNIQUE,
                status TEXT DEFAULT 'pending',
                created_at TEXT,
                confirmed_at TEXT,
                crypto_bot_invoice_id TEXT
            )
        ''')
        
        self.conn.commit()
    
    # ========== МЕТОДЫ ДЛЯ ПОЛЬЗОВАТЕЛЕЙ ==========
    def get_or_create_user(self, user_id: int, username: str = "", first_name: str = "") -> Dict:
        """Получить или создать пользователя"""
        cursor = self.conn.cursor()
        
        cursor.execute(
            'SELECT * FROM users WHERE user_id = ?',
            (user_id,)
        )
        user = cursor.fetchone()
        
        if not user:
            now = datetime.now().isoformat()
            cursor.execute('''
                INSERT INTO users (user_id, username, first_name, registration_date, last_activity)
                VALUES (?, ?, ?, ?, ?)
            ''', (user_id, username, first_name, now, now))
            self.conn.commit()
            
            cursor.execute(
                'SELECT * FROM users WHERE user_id = ?',
                (user_id,)
            )
            user = cursor.fetchone()
        
        # Обновляем последнюю активность
        cursor.execute(
            'UPDATE users SET last_activity = ? WHERE user_id = ?',
            (datetime.now().isoformat(), user_id)
        )
        self.conn.commit()
        
        return self._dict_from_row(cursor, user) if user else None
    
    def update_user_balance(self, user_id: int, amount: float):
        """Обновить баланс пользователя"""
        cursor = self.conn.cursor()
        cursor.execute(
            'UPDATE users SET balance = balance + ? WHERE user_id = ?',
            (amount, user_id)
        )
        
        if amount > 0:
            cursor.execute(
                'UPDATE users SET total_spent = total_spent + ? WHERE user_id = ?',
                (amount, user_id)
            )
        
        self.conn.commit()
    
    def get_user_balance(self, user_id: int) -> float:
        """Получить баланс пользователя"""
        cursor = self.conn.cursor()
        cursor.execute(
            'SELECT balance FROM users WHERE user_id = ?',
            (user_id,)
        )
        result = cursor.fetchone()
        return result[0] if result else 0.0
    
    # ========== МЕТОДЫ ДЛЯ КАТЕГОРИЙ ==========
    def get_all_categories(self) -> List[Dict]:
        """Получить все активные категории"""
        cursor = self.conn.cursor()
        cursor.execute('''
            SELECT * FROM categories 
            WHERE is_active = 1 
            ORDER BY sort_order, name
        ''')
        return [self._dict_from_row(cursor, row) for row in cursor.fetchall()]
    
    def add_category(self, name: str, description: str = "") -> bool:
        """Добавить категорию"""
        try:
            cursor = self.conn.cursor()
            cursor.execute('''
                INSERT INTO categories (name, description)
                VALUES (?, ?)
            ''', (name, description))
            self.conn.commit()
            return True
        except sqlite3.IntegrityError:
            return False
    
    def delete_category(self, category_id: int) -> bool:
        """Удалить категорию"""
        try:
            cursor = self.conn.cursor()
            cursor.execute('DELETE FROM categories WHERE id = ?', (category_id,))
            self.conn.commit()
            return True
        except:
            return False
    
    # ========== МЕТОДЫ ДЛЯ ТОВАРОВ ==========
    def get_products_by_category(self, category_id: int) -> List[Dict]:
        """Получить товары по категории"""
        cursor = self.conn.cursor()
        cursor.execute('''
            SELECT * FROM products 
            WHERE category_id = ? AND is_active = 1 AND stock > 0
            ORDER BY name
        ''', (category_id,))
        return [self._dict_from_row(cursor, row) for row in cursor.fetchall()]
    
    def get_product(self, product_id: int) -> Optional[Dict]:
        """Получить товар по ID"""
        cursor = self.conn.cursor()
        cursor.execute('SELECT * FROM products WHERE id = ?', (product_id,))
        row = cursor.fetchone()
        return self._dict_from_row(cursor, row) if row else None
    
    def add_product(self, name: str, price: float, category_id: int, 
                   description: str = "", stock: int = 0) -> int:
        """Добавить товар"""
        cursor = self.conn.cursor()
        cursor.execute('''
            INSERT INTO products (name, description, price, category_id, stock, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
        ''', (name, description, price, category_id, stock, datetime.now().isoformat()))
        self.conn.commit()
        return cursor.lastrowid
    
    def update_product(self, product_id: int, **kwargs) -> bool:
        """Обновить товар"""
        allowed_fields = ['name', 'description', 'price', 'category_id', 'stock', 'is_active']
        updates = []
        values = []
        
        for field, value in kwargs.items():
            if field in allowed_fields:
                updates.append(f"{field} = ?")
                values.append(value)
        
        if not updates:
            return False
        
        values.append(product_id)
        query = f"UPDATE products SET {', '.join(updates)} WHERE id = ?"
        
        cursor = self.conn.cursor()
        cursor.execute(query, values)
        self.conn.commit()
        return cursor.rowcount > 0
    
    def delete_product(self, product_id: int) -> bool:
        """Удалить товар"""
        cursor = self.conn.cursor()
        cursor.execute('DELETE FROM products WHERE id = ?', (product_id,))
        self.conn.commit()
        return cursor.rowcount > 0
    
    # ========== МЕТОДЫ ДЛЯ ЗАКАЗОВ ==========
    def create_order(self, user_id: int, product_id: int, quantity: int = 1) -> Optional[int]:
        """Создать заказ"""
        product = self.get_product(product_id)
        if not product or product['stock'] < quantity:
            return None
        
        total_price = product['price'] * quantity
        
        cursor = self.conn.cursor()
        cursor.execute('''
            INSERT INTO orders (user_id, product_id, quantity, total_price, created_at)
            VALUES (?, ?, ?, ?, ?)
        ''', (user_id, product_id, quantity, total_price, datetime.now().isoformat()))
        
        # Обновляем количество товара
        cursor.execute(
            'UPDATE products SET stock = stock - ? WHERE id = ?',
            (quantity, product_id)
        )
        
        self.conn.commit()
        return cursor.lastrowid
    
    # ========== МЕТОДЫ ДЛЯ ПОПОЛНЕНИЙ ==========
    def create_deposit(self, user_id: int, amount: float, invoice_id: str) -> int:
        """Создать запись о пополнении"""
        cursor = self.conn.cursor()
        cursor.execute('''
            INSERT INTO deposits (user_id, amount, invoice_id, created_at)
            VALUES (?, ?, ?, ?)
        ''', (user_id, amount, invoice_id, datetime.now().isoformat()))
        self.conn.commit()
        return cursor.lastrowid
    
    def update_deposit_status(self, invoice_id: str, status: str, 
                             crypto_bot_invoice_id: str = None):
        """Обновить статус пополнения"""
        cursor = self.conn.cursor()
        
        if crypto_bot_invoice_id:
            cursor.execute('''
                UPDATE deposits 
                SET status = ?, crypto_bot_invoice_id = ?, confirmed_at = ?
                WHERE invoice_id = ?
            ''', (status, crypto_bot_invoice_id, datetime.now().isoformat(), invoice_id))
        else:
            cursor.execute('''
                UPDATE deposits 
                SET status = ?, confirmed_at = ?
                WHERE invoice_id = ?
            ''', (status, datetime.now().isoformat(), invoice_id))
        
        self.conn.commit()
    
    def get_deposit_by_invoice(self, invoice_id: str) -> Optional[Dict]:
        """Получить пополнение по invoice_id"""
        cursor = self.conn.cursor()
        cursor.execute('SELECT * FROM deposits WHERE invoice_id = ?', (invoice_id,))
        row = cursor.fetchone()
        return self._dict_from_row(cursor, row) if row else None
    
    # ========== ВСПОМОГАТЕЛЬНЫЕ МЕТОДЫ ==========
    def _dict_from_row(self, cursor, row) -> Dict:
        """Конвертировать строку из БД в словарь"""
        if row is None:
            return None
        
        description = cursor.description
        return {description[i][0]: row[i] for i in range(len(description))}
    
    def get_all_users(self) -> List[Dict]:
        """Получить всех пользователей (для админки)"""
        cursor = self.conn.cursor()
        cursor.execute('SELECT * FROM users ORDER BY registration_date DESC')
        return [self._dict_from_row(cursor, row) for row in cursor.fetchall()]
    
    def get_all_products(self) -> List[Dict]:
        """Получить все товары (для админки)"""
        cursor = self.conn.cursor()
        cursor.execute('''
            SELECT p.*, c.name as category_name 
            FROM products p 
            LEFT JOIN categories c ON p.category_id = c.id
            ORDER BY p.created_at DESC
        ''')
        return [self._dict_from_row(cursor, row) for row in cursor.fetchall()]

# Инициализация базы данных
db = Database()

# ========== КЛАССЫ СОСТОЯНИЙ (FSM) ==========
class AdminStates(StatesGroup):
    """Состояния для админ-панели"""
    add_category_name = State()
    add_category_description = State()
    
    add_product_name = State()
    add_product_description = State()
    add_product_price = State()
    add_product_category = State()
    add_product_stock = State()
    
    edit_product_select = State()
    edit_product_field = State()
    edit_product_value = State()
    
    delete_product_confirm = State()
    delete_category_confirm = State()

class UserStates(StatesGroup):
    """Состояния для пользователей"""
    waiting_payment_amount = State()
    buying_product_quantity = State()

# ========== КЛАСС ДЛЯ РАБОТЫ С CRYPTO BOT API ==========
class CryptoBotAPI:
    """Класс для работы с API Crypto Bot (@send)"""
    
    def __init__(self, token: str):
        self.token = token
        self.base_url = "https://pay.crypt.bot/api"
        self.session = None
    
    async def __aenter__(self):
        self.session = aiohttp.ClientSession()
        return self
    
    async def __aexit__(self, exc_type, exc_val, exc_tb):
        if self.session:
            await self.session.close()
    
    async def create_invoice(self, amount: float, currency: str = "USDT", 
                            description: str = "Пополнение баланса") -> Optional[Dict]:
        """Создать счет для оплаты через Crypto Bot"""
        try:
            headers = {
                "Crypto-Pay-API-Token": self.token,
                "Content-Type": "application/json"
            }
            
            payload = {
                "amount": str(amount),
                "asset": currency,
                "description": description,
                "hidden_message": "Спасибо за оплату!",
                "paid_btn_name": "callback",
                "paid_btn_url": "https://t.me/your_bot",
                "allow_comments": False,
                "allow_anonymous": False,
                "expires_in": 3600  # 1 час
            }
            
            async with self.session.post(
                f"{self.base_url}/createInvoice",
                headers=headers,
                json=payload
            ) as response:
                data = await response.json()
                
                if data.get("ok"):
                    return data.get("result")
                else:
                    logger.error(f"Ошибка создания инвойса: {data}")
                    return None
                    
        except Exception as e:
            logger.error(f"Ошибка при создании инвойса: {e}")
            return None
    
    async def get_invoice(self, invoice_id: str) -> Optional[Dict]:
        """Получить информацию о счете"""
        try:
            headers = {
                "Crypto-Pay-API-Token": self.token
            }
            
            params = {
                "invoice_ids": invoice_id
            }
            
            async with self.session.get(
                f"{self.base_url}/getInvoices",
                headers=headers,
                params=params
            ) as response:
                data = await response.json()
                
                if data.get("ok") and data.get("result", {}).get("items"):
                    return data["result"]["items"][0]
                else:
                    return None
                    
        except Exception as e:
            logger.error(f"Ошибка при получении инвойса: {e}")
            return None

# ========== ВСПОМОГАТЕЛЬНЫЕ ФУНКЦИИ ==========
def get_main_keyboard(user_id: int) -> InlineKeyboardMarkup:
    """Клавиатура главного меню с плавными анимациями"""
    builder = InlineKeyboardBuilder()
    
    # Анимированные кнопки с эмодзи
    builder.row(
        InlineKeyboardButton(
            text="🛒 Магазин", 
            callback_data="shop"
        ),
        InlineKeyboardButton(
            text="💰 Мой баланс", 
            callback_data="balance"
        )
    )
    
    builder.row(
        InlineKeyboardButton(
            text="👤 Профиль", 
            callback_data="profile"
        ),
        InlineKeyboardButton(
            text="💳 Пополнить баланс", 
            callback_data="deposit"
        )
    )
    
    builder.row(
        InlineKeyboardButton(
            text="📋 Мои покупки", 
            callback_data="my_orders"
        )
    )
    
    builder.row(
        InlineKeyboardButton(
            text="🆘 Поддержка", 
            callback_data="support"
        )
    )
    
    # Кнопка админ-панели для администраторов
    if user_id in ADMIN_IDS:
        builder.row(
            InlineKeyboardButton(
                text="⚙️ Админ-панель", 
                callback_data="admin_panel"
            )
        )
    
    return builder.as_markup()

def get_admin_keyboard() -> InlineKeyboardMarkup:
    """Клавиатура админ-панели"""
    builder = InlineKeyboardBuilder()
    
    builder.row(
        InlineKeyboardButton(
            text="📦 Управление товарами", 
            callback_data="admin_products"
        )
    )
    
    builder.row(
        InlineKeyboardButton(
            text="📁 Управление категориями", 
            callback_data="admin_categories"
        )
    )
    
    builder.row(
        InlineKeyboardButton(
            text="👥 Пользователи", 
            callback_data="admin_users"
        ),
        InlineKeyboardButton(
            text="📊 Статистика", 
            callback_data="admin_stats"
        )
    )
    
    builder.row(
        InlineKeyboardButton(
            text="🔙 В главное меню", 
            callback_data="main_menu"
        )
    )
    
    return builder.as_markup()

def get_back_keyboard() -> InlineKeyboardMarkup:
    """Кнопка 'Назад'"""
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(
            text="🔙 Назад", 
            callback_data="main_menu"
        )
    )
    return builder.as_markup()

def format_user_profile(user_data: Dict) -> str:
    """Форматирование профиля пользователя"""
    return f"""
👤 <b>Профиль пользователя</b>

📝 Имя: {user_data.get('first_name', 'Не указано')}
👤 Username: @{user_data.get('username', 'Не указан')}
🆔 ID: <code>{user_data.get('user_id')}</code>

💰 Баланс: <b>{user_data.get('balance', 0):.2f} USDT</b>
💸 Всего потрачено: <b>{user_data.get('total_spent', 0):.2f} USDT</b>

📅 Дата регистрации: {user_data.get('registration_date', 'Неизвестно')}
🕐 Последняя активность: {user_data.get('last_activity', 'Неизвестно')}
    """

async def send_with_animation(message: Message, text: str, 
                            reply_markup: InlineKeyboardMarkup = None,
                            delete_previous: bool = False):
    """Отправка сообщения с плавной анимацией"""
    try:
        if delete_previous and message.chat.id:
            try:
                await message.delete()
            except:
                pass
        
        # Имитация "печатает..." с задержкой
        typing_msg = await message.answer("✍️")
        await asyncio.sleep(0.3)
        
        # Отправка основного сообщения
        sent_msg = await message.answer(
            text,
            reply_markup=reply_markup,
            parse_mode=ParseMode.HTML
        )
        
        await typing_msg.delete()
        
        # Добавляем небольшую анимацию
        await asyncio.sleep(0.1)
        
        return sent_msg
        
    except Exception as e:
        logger.error(f"Ошибка при отправке с анимацией: {e}")
        return await message.answer(text, reply_markup=reply_markup, parse_mode=ParseMode.HTML)

# ========== ОСНОВНЫЕ КОМАНДЫ ==========
@dp.message(CommandStart())
async def cmd_start(message: Message):
    """Обработчик команды /start с приветствием"""
    user_id = message.from_user.id
    username = message.from_user.username or ""
    first_name = message.from_user.first_name or ""
    
    # Создаем/получаем пользователя
    user_data = db.get_or_create_user(user_id, username, first_name)
    
    # Приветственное сообщение с анимацией
    welcome_text = f"""
🎉 <b>Добро пожаловать, {first_name}!</b>

✨ <b>Доступные функции:</b>
• 🛒 Автоматическая покупка товаров
• 💳 Пополнение баланса через Crypto Bot
• 👤 Личный кабинет с историей
• ⚙️ Админ-панель (для администраторов)

👇 <b>Используйте кнопки ниже для навигации:</b>
    """
    
    await send_with_animation(
        message,
        welcome_text,
        get_main_keyboard(user_id)
    )

@dp.callback_query(F.data == "main_menu")
async def main_menu(callback: CallbackQuery):
    """Возврат в главное меню"""
    user_id = callback.from_user.id
    await send_with_animation(
        callback.message,
        "🏠 <b>Главное меню</b>\n\nВыберите действие:",
        get_main_keyboard(user_id),
        delete_previous=True
    )
    await callback.answer()

# ========== МОДУЛЬ ПОДДЕРЖКИ ==========
@dp.callback_query(F.data == "support")
async def support_handler(callback: CallbackQuery):
    """Обработчик кнопки поддержки"""
    support_text = f"""
🆘 <b>Поддержка</b>

{SUPPORT_USERNAME}

Появились вопросы? Пишите нашему модератору: {SUPPORT_USERNAME}

Мы ответим вам в ближайшее время! ⏱️
    """
    
    await send_with_animation(
        callback.message,
        support_text,
        get_back_keyboard(),
        delete_previous=True
    )
    await callback.answer("Ссылка на поддержку отправлена!")

# ========== МОДУЛЬ ПРОФИЛЯ ==========
@dp.callback_query(F.data == "profile")
async def profile_handler(callback: CallbackQuery):
    """Показать профиль пользователя"""
    user_id = callback.from_user.id
    user_data = db.get_or_create_user(user_id)
    
    if user_data:
        profile_text = format_user_profile(user_data)
        await send_with_animation(
            callback.message,
            profile_text,
            get_back_keyboard(),
            delete_previous=True
        )
    else:
        await callback.answer("Ошибка загрузки профиля!")
    
    await callback.answer()

# ========== МОДУЛЬ БАЛАНСА И ПОПОЛНЕНИЯ ==========
@dp.callback_query(F.data == "balance")
async def balance_handler(callback: CallbackQuery):
    """Показать баланс"""
    user_id = callback.from_user.id
    balance = db.get_user_balance(user_id)
    
    balance_text = f"""
💰 <b>Ваш баланс</b>

Текущий баланс: <b>{balance:.2f} USDT</b>

💡 <i>Вы можете пополнить баланс через Crypto Bot (@send)</i>
    """
    
    keyboard = InlineKeyboardBuilder()
    keyboard.row(
        InlineKeyboardButton(
            text="💳 Пополнить баланс",
            callback_data="deposit"
        )
    )
    keyboard.row(
        InlineKeyboardButton(
            text="🔙 Назад",
            callback_data="main_menu"
        )
    )
    
    await send_with_animation(
        callback.message,
        balance_text,
        keyboard.as_markup(),
        delete_previous=True
    )
    await callback.answer()

@dp.callback_query(F.data == "deposit")
async def deposit_handler(callback: CallbackQuery, state: FSMContext):
    """Начать процесс пополнения баланса"""
    deposit_text = """
💳 <b>Пополнение баланса</b>

Введите сумму для пополнения (в USDT):

💡 <i>Минимальная сумма: 1 USDT</i>
💡 <i>Максимальная сумма: 10000 USDT</i>
    """
    
    keyboard = InlineKeyboardBuilder()
    keyboard.row(
        InlineKeyboardButton(
            text="🔙 Отмена",
            callback_data="balance"
        )
    )
    
    await send_with_animation(
        callback.message,
        deposit_text,
        keyboard.as_markup(),
        delete_previous=True
    )
    
    await state.set_state(UserStates.waiting_payment_amount)
    await callback.answer()

@dp.message(UserStates.waiting_payment_amount)
async def process_deposit_amount(message: Message, state: FSMContext):
    """Обработка суммы для пополнения"""
    try:
        amount = float(message.text.replace(',', '.'))
        
        if amount < 1:
            await message.answer("❌ Минимальная сумма - 1 USDT")
            return
        if amount > 10000:
            await message.answer("❌ Максимальная сумма - 10000 USDT")
            return
        
        # Создаем invoice через Crypto Bot
        invoice_id = f"deposit_{message.from_user.id}_{int(datetime.now().timestamp())}"
        
        async with CryptoBotAPI(CRYPTO_BOT_TOKEN) as crypto_bot:
            invoice = await crypto_bot.create_invoice(
                amount=amount,
                currency="USDT",
                description=f"Пополнение баланса на {amount} USDT"
            )
            
            if invoice:
                # Сохраняем в БД
                db.create_deposit(
                    user_id=message.from_user.id,
                    amount=amount,
                    invoice_id=invoice_id
                )
                
                # Отправляем счет пользователю
                payment_text = f"""
💳 <b>Счет для оплаты</b>

Сумма: <b>{amount} USDT</b>
ID счета: <code>{invoice_id}</code>

Ссылка для оплаты: {invoice.get('pay_url')}

⏱️ Счет действителен 1 час
                """
                
                keyboard = InlineKeyboardBuilder()
                keyboard.row(
                    InlineKeyboardButton(
                        text="💳 Оплатить через Crypto Bot",
                        url=invoice.get('pay_url')
                    )
                )
                keyboard.row(
                    InlineKeyboardButton(
                        text="🔙 Назад",
                        callback_data="deposit"
                    )
                )
                
                await send_with_animation(
                    message,
                    payment_text,
                    keyboard.as_markup()
                )
                
                await state.clear()
                
            else:
                await message.answer("❌ Ошибка при создании счета. Попробуйте позже.")
                
    except ValueError:
        await message.answer("❌ Пожалуйста, введите корректную сумму (например: 10.5)")
    except Exception as e:
        logger.error(f"Ошибка при создании депозита: {e}")
        await message.answer("❌ Произошла ошибка. Попробуйте позже.")

# ========== МОДУЛЬ МАГАЗИНА ==========
@dp.callback_query(F.data == "shop")
async def shop_handler(callback: CallbackQuery):
    """Показать категории магазина"""
    categories = db.get_all_categories()
    
    if not categories:
        shop_text = """
🛒 <b>Магазин</b>

Категории товаров пока отсутствуют.

Администратор добавит их в ближайшее время! ⏱️
        """
        
        await send_with_animation(
            callback.message,
            shop_text,
            get_back_keyboard(),
            delete_previous=True
        )
        await callback.answer()
        return
    
    shop_text = """
🛒 <b>Магазин</b>

Выберите категорию:
    """
    
    keyboard = InlineKeyboardBuilder()
    
    for category in categories:
        keyboard.row(
            InlineKeyboardButton(
                text=f"📦 {category['name']}",
                callback_data=f"category_{category['id']}"
            )
        )
    
    keyboard.row(
        InlineKeyboardButton(
            text="🔙 В главное меню",
            callback_data="main_menu"
        )
    )
    
    await send_with_animation(
        callback.message,
        shop_text,
        keyboard.as_markup(),
        delete_previous=True
    )
    await callback.answer()

@dp.callback_query(F.data.startswith("category_"))
async def category_handler(callback: CallbackQuery):
    """Показать товары в категории"""
    category_id = int(callback.data.split("_")[1])
    products = db.get_products_by_category(category_id)
    
    if not products:
        await callback.answer("В этой категории пока нет товаров!")
        return
    
    # Получаем информацию о категории
    categories = db.get_all_categories()
    category_name = next((c['name'] for c in categories if c['id'] == category_id), "Категория")
    
    category_text = f"""
📦 <b>{category_name}</b>

Доступные товары:
    """
    
    keyboard = InlineKeyboardBuilder()
    
    for product in products:
        keyboard.row(
            InlineKeyboardButton(
                text=f"{product['name']} - {product['price']} USDT",
                callback_data=f"product_{product['id']}"
            )
        )
    
    keyboard.row(
        InlineKeyboardButton(
            text="🔙 К категориям",
            callback_data="shop"
        ),
        InlineKeyboardButton(
            text="🏠 В главное меню",
            callback_data="main_menu"
        )
    )
    
    await send_with_animation(
        callback.message,
        category_text,
        keyboard.as_markup(),
        delete_previous=True
    )
    await callback.answer()

@dp.callback_query(F.data.startswith("product_"))
async def product_handler(callback: CallbackQuery, state: FSMContext):
    """Показать информацию о товаре"""
    product_id = int(callback.data.split("_")[1])
    product = db.get_product(product_id)
    
    if not product:
        await callback.answer("Товар не найден!")
        return
    
    product_text = f"""
🎁 <b>{product['name']}</b>

📝 Описание:
{product['description'] or 'Без описания'}

💰 Цена: <b>{product['price']} USDT</b>
📦 В наличии: <b>{product['stock']} шт.</b>

👇 Нажмите кнопку ниже для покупки:
    """
    
    keyboard = InlineKeyboardBuilder()
    
    if product['stock'] > 0:
        keyboard.row(
            InlineKeyboardButton(
                text="🛒 Купить товар",
                callback_data=f"buy_{product_id}"
            )
        )
    else:
        keyboard.row(
            InlineKeyboardButton(
                text="❌ Нет в наличии",
                callback_data="no_stock"
            )
        )
    
    keyboard.row(
        InlineKeyboardButton(
            text="🔙 Назад",
            callback_data=f"category_{product['category_id']}"
        ),
        InlineKeyboardButton(
            text="🏠 В главное",
            callback_data="main_menu"
        )
    )
    
    await send_with_animation(
        callback.message,
        product_text,
        keyboard.as_markup(),
        delete_previous=True
    )
    await callback.answer()

@dp.callback_query(F.data.startswith("buy_"))
async def buy_product_handler(callback: CallbackQuery, state: FSMContext):
    """Обработка покупки товара"""
    user_id = callback.from_user.id
    product_id = int(callback.data.split("_")[1])
    
    product = db.get_product(product_id)
    user_balance = db.get_user_balance(user_id)
    
    if not product:
        await callback.answer("Товар не найден!")
        return
    
    if product['stock'] <= 0:
        await callback.answer("Товар закончился!")
        return
    
    if user_balance < product['price']:
        await callback.answer("Недостаточно средств на балансе!")
        
        # Предложить пополнить баланс
        keyboard = InlineKeyboardBuilder()
        keyboard.row(
            InlineKeyboardButton(
                text="💳 Пополнить баланс",
                callback_data="deposit"
            )
        )
        keyboard.row(
            InlineKeyboardButton(
                text="🔙 Назад",
                callback_data=f"product_{product_id}"
            )
        )
        
        await callback.message.answer(
            f"❌ Недостаточно средств!\n\n"
            f"Нужно: {product['price']} USDT\n"
            f"На балансе: {user_balance} USDT\n\n"
            f"Пополните баланс для покупки.",
            reply_markup=keyboard.as_markup()
        )
        return
    
    # Создаем заказ
    order_id = db.create_order(user_id, product_id)
    
    if order_id:
        # Списание средств
        db.update_user_balance(user_id, -product['price'])
        
        # Отправляем товар (в реальном боте здесь была бы логика выдачи товара)
        success_text = f"""
✅ <b>Покупка успешна!</b>

🎁 Товар: {product['name']}
💰 Сумма: {product['price']} USDT
📦 Остаток на складе: {product