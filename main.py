# ══════════════════════════════════════════════════════════════════
#  SABY BOT - ФИНАЛЬНАЯ ВЕРСИЯ (АВТО-ДРАЙВЕР + ИСПРАВЛЕНИЯ)
# ══════════════════════════════════════════════════════════════════
import os
import asyncio
import logging
import sqlite3
import threading
import time
import json
import calendar
from datetime import date, timedelta
from pathlib import Path
from cryptography.fernet import Fernet
from dotenv import load_dotenv

from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
from aiogram.utils.keyboard import ReplyKeyboardBuilder, InlineKeyboardBuilder

from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.common.action_chains import ActionChains
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.chrome.options import Options


# ══════════════════════════════════════════════════════════════════
#  TELEGRAM MINI APP HANDLERS
# ══════════════════════════════════════════════════════════════════
from aiogram.types import WebAppInfo, KeyboardButton

# URL вашего Mini App (замените на свой после деплоя)
MINI_APP_URL = os.getenv("MINI_APP_URL", "https://your-domain.com/webapp")

def get_main_keyboard_with_webapp():
    """Клавиатура с кнопкой открытия Mini App"""
    kb = ReplyKeyboardBuilder()
    kb.button(text="⚙️ Настройки")
    kb.button(text="▶️ Запустить бота")
    kb.button(text="📝 Комментарии")
    kb.button(text="🛑 Стоп")
    # 🔥 Кнопка открытия Mini App
    kb.button(text="🌐 Панель управления", web_app=WebAppInfo(url=MINI_APP_URL))
    kb.adjust(2)
    return kb.as_markup(resize_keyboard=True)

def get_webapp_keyboard():
    """Клавиатура для отправки данных из Mini App"""
    kb = ReplyKeyboardBuilder()
    kb.button(text="✅ Сохранить настройки", web_app=WebAppInfo(url=MINI_APP_URL))
    return kb.as_markup(resize_keyboard=True)


# Загружаем переменные окружения
load_dotenv()

# ══════════════════════════════════════════════════════════════════
#  КОНФИГУРАЦИЯ
# ══════════════════════════════════════════════════════════════════
BOT_TOKEN = os.getenv("BOT_TOKEN")
if not BOT_TOKEN:
    raise ValueError("❌ BOT_TOKEN не найден!")

DB_FILE = "saby_bot.db"
URL = "https://online.sbis.ru/auth/"

STAGES = ["Определить объем работ", "Выполнение", "Сопровождение", "Доработка"]
DEFAULT_COMMENTS = {
    "Определить объем работ": "Проработка БП клиента, анализ и формирование сметы",
    "Выполнение": "Формирование настроек по задаче клиента",
    "Сопровождение": "Клиенту настройки предоставлены, идет тестирование у клиента",
    "Доработка": "Предоставление информации для ОТК",
}

active_threads = {}
stop_events = {}
bot = None  # Глобальная переменная

# ══════════════════════════════════════════════════════════════════
#  БЕЗОПАСНОСТЬ
# ══════════════════════════════════════════════════════════════════
KEY_FILE = ".bot_key.key"


def get_cipher():
    if not Path(KEY_FILE).exists():
        key = Fernet.generate_key()
        with open(KEY_FILE, 'wb') as f:
            f.write(key)
    else:
        with open(KEY_FILE, 'rb') as f:
            key = f.read()
    return Fernet(key)


def encrypt_password(password: str) -> str:
    return get_cipher().encrypt(password.encode()).decode()


def decrypt_password(token: str) -> str:
    return get_cipher().decrypt(token.encode()).decode()


# ══════════════════════════════════════════════════════════════════
#  БАЗА ДАННЫХ
# ══════════════════════════════════════════════════════════════════
def init_db():
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute('''CREATE TABLE IF NOT EXISTS config (key TEXT PRIMARY KEY, value TEXT)''')
    c.execute('''CREATE TABLE IF NOT EXISTS users (
        user_id INTEGER PRIMARY KEY, login TEXT, password_enc TEXT,
        start_day TEXT, start_month TEXT, start_year TEXT, driver_path TEXT, headless TEXT
    )''')
    c.execute('''CREATE TABLE IF NOT EXISTS comments (
        user_id INTEGER, stage TEXT, comment TEXT, PRIMARY KEY (user_id, stage)
    )''')
    c.execute('''CREATE TABLE IF NOT EXISTS bot_stats (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        event_type TEXT, user_id INTEGER,
        timestamp DATETIME DEFAULT CURRENT_TIMESTAMP, details TEXT
    )''')
    conn.commit()
    conn.close()


def get_admin_id():
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute('SELECT value FROM config WHERE key = ?', ('admin_id',))
    row = c.fetchone()
    conn.close()
    return int(row[0]) if row else None


def set_admin_id(admin_id: int):
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute('''INSERT OR REPLACE INTO config VALUES (?, ?)''', ('admin_id', str(admin_id)))
    conn.commit()
    conn.close()


def save_user_settings(user_id, login, password_enc, day, month, year, driver_path, headless):
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute('''INSERT OR REPLACE INTO users VALUES (?, ?, ?, ?, ?, ?, ?, ?)''',
              (user_id, login, password_enc, day, month, year, driver_path, str(headless)))
    conn.commit()
    conn.close()


def load_user_settings(user_id):
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute('SELECT * FROM users WHERE user_id = ?', (user_id,))
    row = c.fetchone()
    conn.close()
    if row:
        return {
            'login': row[1], 'password_enc': row[2], 'day': row[3],
            'month': row[4], 'year': row[5],
            'driver_path': row[6] if len(row) > 6 and row[6] else '',
            'headless': row[7] == 'True' if len(row) > 7 and row[7] else False
        }
    return None


def save_comment(user_id, stage, comment):
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute('''INSERT OR REPLACE INTO comments VALUES (?, ?, ?)''', (user_id, stage, comment))
    conn.commit()
    conn.close()


def load_comments(user_id):
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute('SELECT stage, comment FROM comments WHERE user_id = ?', (user_id,))
    rows = c.fetchall()
    conn.close()
    comments = {s: DEFAULT_COMMENTS[s] for s in STAGES}
    for stage, comment in rows: comments[stage] = comment
    return comments


def log_event(event_type, user_id, details=""):
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute('''INSERT INTO bot_stats (event_type, user_id, details) VALUES (?, ?, ?)''',
              (event_type, user_id, details))
    conn.commit()
    conn.close()


def get_stats():
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute('SELECT COUNT(*) FROM users');
    total_users = c.fetchone()[0]
    c.execute('SELECT COUNT(*) FROM bot_stats');
    total_events = c.fetchone()[0]
    c.execute("SELECT COUNT(*) FROM bot_stats WHERE event_type = 'bot_start'");
    bot_starts = c.fetchone()[0]
    c.execute("SELECT COUNT(*) FROM bot_stats WHERE event_type = 'task_processed'");
    tasks_processed = c.fetchone()[0]
    c.execute("SELECT timestamp FROM bot_stats ORDER BY id DESC LIMIT 1")
    last_activity = c.fetchone()
    conn.close()
    return {
        'total_users': total_users, 'total_events': total_events,
        'bot_starts': bot_starts, 'tasks_processed': tasks_processed,
        'last_activity': last_activity[0] if last_activity else "Нет данных"
    }


# ══════════════════════════════════════════════════════════════════
#  ЛОГГЕР
# ══════════════════════════════════════════════════════════════════
class TelegramLogHandler(logging.Handler):
    def __init__(self, bot, chat_id, loop):
        super().__init__()
        self.bot = bot
        self.chat_id = chat_id
        self.loop = loop

    def emit(self, record):
        msg = self.format(record)
        try:
            asyncio.run_coroutine_threadsafe(self._send_message(msg), self.loop)
        except Exception as e:
            print(f"Log error: {e}")

    async def _send_message(self, msg):
        try:
            await self.bot.send_message(self.chat_id, f"<code>{msg}</code>", parse_mode="HTML")
        except:
            pass


# ══════════════════════════════════════════════════════════════════
#  SELENIUM (АВТО-ДРАЙВЕР)
# ══════════════════════════════════════════════════════════════════
def create_driver(headless=False):
    options = Options()
    if headless: options.add_argument("--headless=new")
    options.add_argument("--window-size=1920,1080")
    options.add_argument("--no-sandbox")
    options.add_argument("--disable-dev-shm-usage")
    options.add_argument("--disable-blink-features=AutomationControlled")
    options.add_experimental_option("excludeSwitches", ["enable-automation"])
    options.add_experimental_option("useAutomationExtension", False)
    options.add_argument("user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36")
    options.add_argument("--disable-gpu")
    options.add_argument("--disable-extensions")

    try:
        # 🔥 В Selenium 4.6+ драйвер скачивается сам, если его нет
        driver = webdriver.Chrome(options=options)
    except Exception as e:
        err = str(e).lower()
        if "chrome not reachable" in err or "failed to start" in err:
            raise Exception("❌ Google Chrome не установлен! Установите браузер.")
        elif "could not reach host" in err:
            raise Exception("❌ Нет интернета или антивирус блокирует. Проверьте сеть.")
        else:
            raise Exception(f"❌ Ошибка запуска: {str(e)[:150]}")

    driver.execute_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined})")
    return driver


def do_login(driver, login, password):
    log = logging.getLogger("saby")
    wait = WebDriverWait(driver, 30)
    try:
        log.info("🔐 Авторизация...")
        driver.get(URL)
        time.sleep(5)
        login_found = False
        for attempt in range(3):
            try:
                login_field = wait.until(EC.element_to_be_clickable(
                    (By.CSS_SELECTOR, "input[placeholder*='елефон'], input[placeholder*='огин'], input[type='text']")))
                login_field.clear();
                login_field.send_keys(login);
                time.sleep(1)
                login_found = True;
                break
            except:
                time.sleep(2)
        if not login_found: return False

        try:
            continue_btn = wait.until(EC.element_to_be_clickable(
                (By.CSS_SELECTOR, "div.auth-AdaptiveLoginForm__loginButtonImage, button[type='submit']")))
            driver.execute_script("arguments[0].click();", continue_btn);
            time.sleep(2)
        except:
            pass

        try:
            pw_field = wait.until(EC.element_to_be_clickable((By.CSS_SELECTOR, "input[type='password']")))
            pw_field.clear();
            pw_field.send_keys(password);
            time.sleep(1)
        except:
            return False

        try:
            login_btn = wait.until(EC.element_to_be_clickable(
                (By.CSS_SELECTOR, "div.auth-AdaptiveLoginForm__loginButtonImage, button[type='submit']")))
            driver.execute_script("arguments[0].click();", login_btn);
            time.sleep(5)
        except:
            pass

        time.sleep(3)
        return "auth" not in driver.current_url.lower()
    except Exception as e:
        log.error(f"Ошибка входа: {e}")
        return False


def _get_scroll_container(driver):
    try:
        sc = driver.execute_script("""
        const item = document.querySelector('.edws-MainColumn__info');
        if (!item) return null;
        let el = item.parentElement;
        while (el) {
            const style = window.getComputedStyle(el);
            if (style.overflowY === 'auto' || style.overflowY === 'scroll') return el;
            el = el.parentElement;
        }
        return document.documentElement;
        """)
        if not sc: sc = driver.find_element(By.TAG_NAME, "html")
        return sc
    except:
        return driver.find_element(By.TAG_NAME, "html")


def _wait_overlay_gone(driver, timeout=10):
    try:
        WebDriverWait(driver, timeout).until(
            EC.invisibility_of_element_located((By.CSS_SELECTOR, "div.controls-Container__overlay")))
    except:
        pass
    time.sleep(0.3)


def _pick_calendar_day(driver, wait, target):
    log = logging.getLogger("saby")
    date_str = target.strftime("%Y-%m-%d")
    try:
        time.sleep(1.5)

        def get_cell():
            return driver.execute_script(f"""
                const allEls = Array.from(document.querySelectorAll('[data-date="{date_str}"]'));
                const visible = allEls.filter(el => el.offsetParent !== null);
                return visible.length ? visible[visible.length - 1] : null;
            """)

        cell = get_cell()
        if not cell: return
        driver.execute_script("arguments[0].scrollIntoView({block:'center', inline:'center'});", cell)
        time.sleep(0.3)
        ActionChains(driver).move_to_element(cell).pause(0.2).click().perform()
        time.sleep(0.8)
        cell2 = get_cell()
        if cell2:
            driver.execute_script("arguments[0].scrollIntoView({block:'center', inline:'center'});", cell2)
            time.sleep(0.2)
            ActionChains(driver).move_to_element(cell2).pause(0.2).click().perform()
        else:
            ActionChains(driver).move_to_element(cell).pause(0.2).click().perform()
        time.sleep(0.8)
    except:
        pass


def _set_time_fields(driver, wait):
    try:
        try:
            WebDriverWait(driver, 5).until(
                EC.invisibility_of_element_located((By.CSS_SELECTOR, ".controls-CompactDatePicker")))
        except:
            pass
        time.sleep(0.5)
        all_inputs = driver.find_elements(By.CSS_SELECTOR, "input.controls-Field[type='text']")
        visible = [inp for inp in all_inputs if inp.is_displayed()][:2]
        for inp in visible:
            try:
                driver.execute_script("arguments[0].scrollIntoView({block:'center'});", inp)
                time.sleep(0.2)
                driver.execute_script("arguments[0].focus(); arguments[0].click();", inp)
                time.sleep(0.3)
                inp.send_keys(Keys.CONTROL + "a");
                inp.send_keys(Keys.DELETE);
                inp.send_keys("00")
                time.sleep(0.3);
                inp.send_keys(Keys.TAB);
                time.sleep(0.2)
            except:
                pass
    except:
        pass


def _find_date_button_in_popup(driver, log):
    selectors = [".controls-DateLink__link", "[data-qa='DateLinkView__template']", "[class*='DateLink']"]
    for sel in selectors:
        try:
            btns = driver.find_elements(By.CSS_SELECTOR, sel)
            visible = [b for b in btns if b.is_displayed()]
            if visible: return visible[0]
        except:
            continue
    return None


def set_time_entry(driver, index, task_date):
    log = logging.getLogger("saby")
    wait = WebDriverWait(driver, 15)
    try:
        time_icon = wait.until(EC.element_to_be_clickable((By.CSS_SELECTOR, "span.icon-Time")))
        driver.execute_script("arguments[0].scrollIntoView({block:'center'});", time_icon)
        _wait_overlay_gone(driver)
        driver.execute_script("arguments[0].click();", time_icon)
        time.sleep(2)
        date_btn = _find_date_button_in_popup(driver, log)
        if date_btn:
            try:
                date_btn.click()
            except:
                driver.execute_script("arguments[0].click();", date_btn)
            time.sleep(1.5)
        else:
            return
        _pick_calendar_day(driver, wait, task_date)
        _set_time_fields(driver, wait)
        confirm_btn = wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, "span.icon-Yes")))
        driver.execute_script("arguments[0].click();", confirm_btn);
        time.sleep(1)
        try:
            ActionChains(driver).send_keys(Keys.ESCAPE).perform()
        except:
            pass
    except Exception as e:
        log.error(f"Ошибка времени: {e}")


def process_task(driver, index, stage_comments, task_date):
    log = logging.getLogger("saby")
    wait = WebDriverWait(driver, 25)
    try:
        log.info("📝 Форма комментария...")
        button_selectors = [
            (By.CSS_SELECTOR, "span.icon-Lenta"), (By.CSS_SELECTOR, "[class*='icon-Lenta']"),
            (By.CSS_SELECTOR, "button[class*='Comment']"), (By.CSS_SELECTOR, "[data-qa*='comment']"),
            (By.CSS_SELECTOR, "span[class*='icon'][class*='message']"),
            (By.CSS_SELECTOR, "div[class*='Header'] button:last-child")
        ]
        clicked = False
        for selector in button_selectors:
            try:
                feed_btn = wait.until(EC.element_to_be_clickable(selector))
                driver.execute_script("arguments[0].scrollIntoView({block:'center'});", feed_btn)
                time.sleep(0.5);
                _wait_overlay_gone(driver);
                feed_btn.click()
                log.info("✅ Кнопка нажата");
                clicked = True;
                time.sleep(2);
                break
            except:
                continue
        if not clicked: log.warning("⚠️ Кнопка не найдена")

        stage_el = wait.until(EC.presence_of_element_located((By.CSS_SELECTOR,
                                                              "div.edo3-TimelineDocflowEvent__style-active, div[class*='Stage'], span[class*='Stage']")))
        stage = stage_el.get_attribute("title") or stage_el.text.strip()
        comment = stage_comments.get(stage) or DEFAULT_COMMENTS.get("Выполнение", "Работа по задаче")

        comment_field = None
        for sel in ["p.textEditor_Viewer__Paragraph_empty", "div[contenteditable='true']", "textarea[class*='comment']",
                    "div[class*='CommentInput']"]:
            try:
                comment_field = wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, sel)))
                log.info(f"✅ Поле: {sel}");
                break
            except:
                continue

        if comment_field:
            driver.execute_script("arguments[0].scrollIntoView({block:'center'});", comment_field)
            _wait_overlay_gone(driver);
            time.sleep(0.5)
            driver.execute_script("arguments[0].click();", comment_field)
            try:
                active_editor = WebDriverWait(driver, 6).until(
                    EC.presence_of_element_located((By.CSS_SELECTOR, "div[contenteditable='true']")))
                active_editor.send_keys(comment)
            except:
                comment_field.send_keys(comment)
            time.sleep(0.5)

            for sel in [(By.CSS_SELECTOR, "span.icon-BtArrow"), (By.CSS_SELECTOR, "button[class*='Send']")]:
                try:
                    send_btn = wait.until(EC.presence_of_element_located(sel))
                    _wait_overlay_gone(driver);
                    send_btn.click();
                    log.info("✅ Отправлено");
                    time.sleep(1.5);
                    break
                except:
                    continue
            set_time_entry(driver, index, task_date)
            log.info(f"✅ Задача {index} обработана")
            log_event('task_processed', 0, f"Task {index} processed")
    except Exception as e:
        log.error(f"Ошибка задачи: {e}")


def navigate_to_tasks(driver, log):
    wait = WebDriverWait(driver, 30)
    for attempt in range(3):
        try:
            log.info(f"📂 Переход в Задачи (попытка {attempt + 1})...")
            time.sleep(2)
            try:
                tasks_btn = wait.until(EC.element_to_be_clickable(
                    (By.XPATH, "//span[contains(@class, 'NavigationPanels') and contains(text(), 'Задачи')]")))
                driver.execute_script("arguments[0].scrollIntoView({block:'center'});", tasks_btn)
                time.sleep(0.5);
                tasks_btn.click();
                log.info("✅ Задачи открыты");
                time.sleep(3)
            except:
                if attempt == 2: return False
                continue

            log.info("🔍 Фильтр...")
            for sel in [(By.XPATH, "//*[text()='Всего' or text()='Все' or text()='Все задачи']"),
                        (By.CSS_SELECTOR, "div[class*='Filter']")]:
                try:
                    all_btn = wait.until(EC.element_to_be_clickable(sel));
                    all_btn.click();
                    time.sleep(2);
                    break
                except:
                    continue

            time.sleep(3)
            if len(driver.find_elements(By.CSS_SELECTOR, ".edws-MainColumn__info")) > 0: return True
            return True
        except Exception as e:
            log.error(f"❌ Навигация: {e}")
            if attempt == 2: return False
            time.sleep(3)
    return False


def run_bot_task(user_id, login, password, stage_comments, start_date, headless, bot, loop, stop_event):
    log = logging.getLogger("saby")
    log.handlers = []
    tg_handler = TelegramLogHandler(bot, user_id, loop)
    tg_handler.setFormatter(logging.Formatter('%(asctime)s | %(levelname)s | %(message)s', '%H:%M:%S'))
    log.addHandler(tg_handler);
    log.setLevel(logging.DEBUG)
    driver = None
    try:
        log.info(f"🚀 <b>ЗАПУСК</b> ({'Фоновый' if headless else 'Видимый'})")
        log.info(f"📅 Дата: {start_date}")

        for attempt in range(3):
            try:
                log.info(f"🌐 Браузер (попытка {attempt + 1})...")
                driver = create_driver(headless=headless)
                log.info("✅ Браузер запущен");
                break
            except Exception as e:
                log.warning(f"⚠️ Ошибка драйвера: {e}")
                if attempt == 2: raise
                time.sleep(2)

        if not do_login(driver, login, password): raise Exception("Не удалось войти в СБИС")
        log.info("⏳ Загрузка интерфейса...");
        time.sleep(5)

        if stop_event.is_set(): raise Exception("Остановлено")
        if not navigate_to_tasks(driver, log): raise Exception("Не удалось перейти в Задачи")

        log.info("🔍 Поиск задач...")
        scroll_container = _get_scroll_container(driver)
        TASK_FILTER = "Наряд с предпроектом"
        collected_tasks, collected_order, prev_scroll_height, same_height_streak = {}, [], 0, 0

        for _ in range(300):
            if stop_event.is_set(): break
            try:
                visible_cells = driver.find_elements(By.CSS_SELECTOR, ".edws-MainColumn__info")
                for cell in visible_cells:
                    try:
                        full_text = cell.text.strip()
                        if full_text and TASK_FILTER.lower() in full_text.lower():
                            key = full_text[:200]
                            if key not in collected_tasks: collected_tasks[key] = full_text; collected_order.append(key)
                    except:
                        pass

                scroll_info = driver.execute_script("""
                    const el = arguments[0];
                    return { scrollTop: el.scrollTop, scrollHeight: el.scrollHeight, clientHeight: el.clientHeight, atBottom: el.scrollTop + el.clientHeight >= el.scrollHeight - 5 };
                """, scroll_container)

                if scroll_info['atBottom']:
                    if scroll_info['scrollHeight'] == prev_scroll_height:
                        same_height_streak += 1
                        if same_height_streak >= 3: log.info("📜 Конец списка"); break
                    else:
                        same_height_streak = 0
                    prev_scroll_height = scroll_info['scrollHeight']

                driver.execute_script("arguments[0].scrollTop += 1500;", scroll_container);
                time.sleep(1.5)
            except:
                continue

        total = len(collected_tasks);
        log.info(f"✅ Найдено задач: {total}")
        if total > 0:
            driver.execute_script("arguments[0].scrollTop = 0;", scroll_container);
            time.sleep(1.5)
            for task_num, task_full_text in enumerate([collected_tasks[k] for k in collected_order]):
                if stop_event.is_set(): break
                task_date = start_date + timedelta(days=task_num)
                try:
                    driver.execute_script("arguments[0].scrollTop = 0;", scroll_container);
                    time.sleep(1.0)
                    cell = None
                    for _ in range(50):
                        for c in driver.find_elements(By.CSS_SELECTOR, ".edws-MainColumn__info"):
                            if task_full_text[:80].lower() in c.text.strip().lower(): cell = c; break
                        if cell: break
                        driver.execute_script("arguments[0].scrollTop += 1500;", scroll_container);
                        time.sleep(0.8)

                    if not cell: continue
                    driver.execute_script("arguments[0].scrollIntoView({block:'center'});", cell)
                    time.sleep(0.5);
                    driver.execute_script("arguments[0].click();", cell);
                    time.sleep(3.5)
                    process_task(driver, task_num, stage_comments, task_date)

                    for _ in range(3):
                        try:
                            ActionChains(driver).send_keys(Keys.ESCAPE).perform(); time.sleep(0.5)
                        except:
                            break
                    time.sleep(2.0)
                except Exception as e:
                    log.error(f"❌ Ошибка задачи {task_num}: {e}")
        log.info("🎉 <b>БОТ ЗАВЕРШИЛ РАБОТУ</b>")
    except Exception as e:
        log.error(f"❌ <b>КРИТИЧЕСКАЯ ОШИБКА:</b> {str(e)[:300]}")
    finally:
        if driver:
            try:
                driver.quit(); log.info("🚪 Браузер закрыт")
            except:
                pass
        log.removeHandler(tg_handler)


# ══════════════════════════════════════════════════════════════════
#  FSM & КЛАВИАТУРЫ
# ══════════════════════════════════════════════════════════════════
class SetupState(StatesGroup):
    waiting_for_admin_id = State()
    waiting_for_login = State()
    waiting_for_password = State()
    waiting_for_date = State()
    waiting_for_browser_mode = State()
    waiting_for_settings_confirm = State()
    waiting_for_settings_menu = State()


def get_main_keyboard():
    kb = ReplyKeyboardBuilder();
    kb.button(text="⚙️ Настройки");
    kb.button(text="▶️ Запустить бота")
    kb.button(text="📝 Комментарии");
    kb.button(text="🛑 Стоп");
    kb.adjust(2)
    return kb.as_markup(resize_keyboard=True)


def get_admin_panel_keyboard():
    kb = ReplyKeyboardBuilder();
    kb.button(text="📊 Статистика");
    kb.button(text="👥 Пользователи")
    kb.button(text="📋 Логи");
    kb.button(text="↩️ Назад");
    kb.adjust(2)
    return kb.as_markup(resize_keyboard=True)


def get_browser_mode_keyboard():
    kb = InlineKeyboardBuilder();
    kb.button(text="🖥 Видимый режим", callback_data="browser_visible")
    kb.button(text="👁 Фоновый режим", callback_data="browser_headless");
    kb.adjust(2)
    return kb.as_markup()


def get_confirm_keyboard():
    kb = InlineKeyboardBuilder();
    kb.button(text="✅ Да", callback_data="settings_confirm_yes")
    kb.button(text="❌ Нет", callback_data="settings_confirm_no");
    kb.adjust(2)
    return kb.as_markup()


def get_settings_menu_keyboard():
    kb = InlineKeyboardBuilder()
    kb.button(text="📝 Логин", callback_data="change_login");
    kb.button(text="🔑 Пароль", callback_data="change_password")
    kb.button(text="📅 Дата", callback_data="change_date");
    kb.button(text="🖥 Режим", callback_data="change_browser")
    kb.button(text="↩️ Назад", callback_data="settings_back");
    kb.adjust(2)
    return kb.as_markup()


async def create_calendar(year: int, month: int) -> InlineKeyboardMarkup:
    month_names = ["Январь", "Февраль", "Март", "Апрель", "Май", "Июнь", "Июль", "Август", "Сентябрь", "Октябрь",
                   "Ноябрь", "Декабрь"]
    today = date.today();
    is_current = (year == today.year and month == today.month)
    buttons = [[InlineKeyboardButton(text=f"📅 {month_names[month - 1]} {year}", callback_data="ignore-cal")]]
    prev_y, prev_m = (year - 1, 12) if month == 1 else (year, month - 1)
    next_y, next_m = (year + 1, 1) if month == 12 else (year, month + 1)
    buttons.append([
        InlineKeyboardButton(text="◀️", callback_data=f"cal_prev_{prev_y}_{prev_m}"),
        InlineKeyboardButton(text="📍", callback_data="cal_today"),
        InlineKeyboardButton(text="▶️", callback_data=f"cal_next_{next_y}_{next_m}")
    ])
    buttons.append(
        [InlineKeyboardButton(text=d, callback_data="ignore-cal") for d in ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]])
    for week in calendar.monthcalendar(year, month):
        row = []
        for day in week:
            if day == 0:
                row.append(InlineKeyboardButton(text="·", callback_data="ignore-cal"))
            elif is_current and day == today.day:
                row.append(InlineKeyboardButton(text=f"●{day}", callback_data=f"cal_select_{year}_{month}_{day}"))
            else:
                row.append(InlineKeyboardButton(text=str(day), callback_data=f"cal_select_{year}_{month}_{day}"))
        buttons.append(row)
    buttons.append([InlineKeyboardButton(text="❌ Отмена", callback_data="cal_cancel")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)


# ══════════════════════════════════════════════════════════════════
#  ОБРАБОТЧИКИ
# ══════════════════════════════════════════════════════════════════
async def cmd_start(message: types.Message, state: FSMContext):
    await message.answer(git checkout -b gh-pages
        "🤖 <b>SABY BOT</b>\nВыберите действие или откройте панель управления:",
        reply_markup=get_main_keyboard_with_webapp(),
        parse_mode="HTML"
    )
    log_event('bot_start', message.from_user.id)

async def cmd_sdadmin(message: types.Message, state: FSMContext):
    if get_admin_id() is not None:
        await message.answer(f"⚠️ Админ уже есть: {get_admin_id()}\nИспользуйте /sd");
        return
    await message.answer(f"🔐 <b>Настройка админа</b>\nВаш ID: <code>{message.from_user.id}</code>\nОтправьте числом",
                         parse_mode="HTML")
    await state.set_state(SetupState.waiting_for_admin_id)


async def cmd_sd(message: types.Message):
    if message.from_user.id != get_admin_id():
        await message.answer("⛔ Доступ запрещён");
        return
    await message.answer("🔧 <b>ПАНЕЛЬ УПРАВЛЕНИЯ</b>", reply_markup=get_admin_panel_keyboard(), parse_mode="HTML")


async def process_admin_id(message: types.Message, state: FSMContext):
    try:
        set_admin_id(int(message.text.strip()))
        try:
            await message.delete()
        except:
            pass
        await message.answer("✅ Админ сохранён.\n📝 Введите <b>логин</b> от СБИС:", parse_mode="HTML")
        await state.set_state(SetupState.waiting_for_login)
    except:
        await message.answer("❌ Введите число!")


async def handle_admin_panel(message: types.Message):
    if message.from_user.id != get_admin_id(): return
    if message.text == "📊 Статистика":
        s = get_stats()
        await message.answer(
            f"📊 <b>СТАТИСТИКА</b>\n👥 Пользователей: {s['total_users']}\n🚀 Запусков: {s['bot_starts']}\n✅ Задач: {s['tasks_processed']}",
            reply_markup=get_admin_panel_keyboard(), parse_mode="HTML")
    elif message.text == "👥 Пользователи":
        conn = sqlite3.connect(DB_FILE);
        c = conn.cursor();
        c.execute('SELECT user_id, login FROM users');
        users = c.fetchall();
        conn.close()
        txt = "👥 <b>Пользователи:</b>\n" + "\n".join([f"ID: {u[0]} | {u[1]}" for u in users]) if users else "Пусто"
        await message.answer(txt, reply_markup=get_admin_panel_keyboard(), parse_mode="HTML")
    elif message.text == "↩️ Назад":
        await message.answer("🤖 <b>SABY BOT</b>", reply_markup=get_main_keyboard(), parse_mode="HTML")


async def cmd_settings(message: types.Message, state: FSMContext):
    settings = load_user_settings(message.from_user.id)
    if not settings or not settings.get('login'):
        await message.answer("⚙️ <b>Настройка</b>\n📝 Введите <b>логин</b> от СБИС:", parse_mode="HTML")
        await state.set_state(SetupState.waiting_for_login);
        return

    hl = "👁 Фоновый" if settings.get('headless') else "🖥 Видимый"
    await message.answer(
        f"⚙️ <b>Текущие:</b>\nЛогин: {settings['login']}\nДата: {settings['day']}.{settings['month']}.{settings['year']}\nРежим: {hl}\n\nИзменить?",
        reply_markup=get_confirm_keyboard(), parse_mode="HTML")
    await state.set_state(SetupState.waiting_for_settings_confirm)


async def process_settings_confirm(callback: types.CallbackQuery, state: FSMContext):
    if callback.data == "settings_confirm_yes":
        await callback.message.edit_text("🔧 <b>Изменить:</b>", reply_markup=get_settings_menu_keyboard(),
                                         parse_mode="HTML")
        await state.set_state(SetupState.waiting_for_settings_menu);
        await callback.answer()
    else:
        await callback.answer("↩️");
        await callback.message.delete()
        await callback.message.answer("🤖 <b>SABY BOT</b>", reply_markup=get_main_keyboard(), parse_mode="HTML")
        await state.clear()


async def process_settings_menu(callback: types.CallbackQuery, state: FSMContext):
    settings = load_user_settings(callback.from_user.id)
    if callback.data == "settings_back":
        await callback.answer("↩️");
        await callback.message.delete()
        await callback.message.answer("🤖 <b>SABY BOT</b>", reply_markup=get_main_keyboard(), parse_mode="HTML")
        await state.clear();
        return
    if callback.data == "change_login":
        await callback.message.edit_text(f"📝 <b>Логин</b>\nТекущий: {settings.get('login', '-')}\nВведите новый:",
                                         parse_mode="HTML")
        await state.set_state(SetupState.waiting_for_login);
        await callback.answer()
    elif callback.data == "change_password":
        await callback.message.edit_text("🔑 <b>Пароль</b>\nВведите новый:", parse_mode="HTML")
        await state.set_state(SetupState.waiting_for_password);
        await callback.answer()
    elif callback.data == "change_date":
        y, m = int(settings.get('year', date.today().year)), int(settings.get('month', date.today().month))
        await callback.message.edit_text("📅 <b>Дата</b>\nВыберите:", reply_markup=await create_calendar(y, m),
                                         parse_mode="HTML")
        await state.set_state(SetupState.waiting_for_date);
        await callback.answer()
    elif callback.data == "change_browser":
        await callback.message.edit_text("🖥 <b>Режим</b>\nВыберите:", reply_markup=get_browser_mode_keyboard(),
                                         parse_mode="HTML")
        await state.set_state(SetupState.waiting_for_browser_mode);
        await callback.answer()


async def process_login(message: types.Message, state: FSMContext):
    user_id = message.from_user.id;
    settings = load_user_settings(user_id)
    if not settings or not settings.get('login'):
        await state.update_data(login=message.text)
        try:
            await message.delete()
        except:
            pass
        await message.answer("🔑 Введите <b>пароль</b>:", parse_mode="HTML")
        await state.set_state(SetupState.waiting_for_password);
        return

    # Если меняем логин
    pw = settings.get('password_enc', '');
    d, m, y = settings.get('day', '01'), settings.get('month', '01'), settings.get('year', '2026')
    hl = settings.get('headless', False)
    save_user_settings(user_id, message.text, pw, d, m, y, '', hl)
    try:
        await message.delete()
    except:
        pass
    await message.answer("✅ <b>Логин изменён!</b>", reply_markup=get_main_keyboard(), parse_mode="HTML")
    await state.clear()


async def process_password(message: types.Message, state: FSMContext):
    user_id = message.from_user.id;
    settings = load_user_settings(user_id)
    if not settings or not settings.get('login'):
        await state.update_data(password=message.text)
        try:
            await message.delete()
        except:
            pass
        # 🔥 СРАЗУ НА ДАТУ, БЕЗ ДРАЙВЕРА
        today = date.today()
        await message.answer("📅 <b>Выберите дату начала:</b>",
                             reply_markup=await create_calendar(today.year, today.month), parse_mode="HTML")
        await state.set_state(SetupState.waiting_for_date);
        return

    # Если меняем пароль
    l = settings.get('login', '');
    d, m, y = settings.get('day', '01'), settings.get('month', '01'), settings.get('year', '2026')
    hl = settings.get('headless', False)
    save_user_settings(user_id, l, encrypt_password(message.text), d, m, y, '', hl)
    try:
        await message.delete()
    except:
        pass
    await message.answer("✅ <b>Пароль изменён!</b>", reply_markup=get_main_keyboard(), parse_mode="HTML")
    await state.clear()


async def process_browser_mode(callback: types.CallbackQuery, state: FSMContext):
    uid = callback.from_user.id
    state_data = await state.get_data()
    settings = load_user_settings(uid)

    # 🔥 Отладка - выводим в консоль что происходит
    print(f"🔘 Browser mode callback: {callback.data}")
    print(f"📦 State data: {state_data}")
    print(f"💾 Settings: {settings}")

    headless = (callback.data == "browser_headless")
    mode_text = "👁 Фоновый" if headless else "🖥 Видимый"

    # 🔥 Проверяем, первичная настройка или изменение
    if not settings or not settings.get('login'):
        # Первичная настройка
        l = state_data.get('login', '')
        pw = state_data.get('password', '')
        d = state_data.get('day', '01')
        m = state_data.get('month', '01')
        y = state_data.get('year', '2026')

        print(f"📝 Первичная настройка: login={l}, pass={'*' if pw else 'None'}, date={d}.{m}.{y}")

        if not l or not pw:
            # 🔥 Если нет логина или пароля - показываем ошибку
            await callback.answer("⚠️ Сначала введите логин и пароль!", show_alert=True)
            return

        save_user_settings(uid, l, encrypt_password(pw), d, m, y, '', headless)

        await callback.answer(f"✅ Режим: {mode_text}", show_alert=False)

        try:
            await callback.message.delete()
        except:
            pass

        await callback.message.answer(
            f"✅ <b>Настройка завершена!</b>\n\n"
            f"👤 Логин: <code>{l}</code>\n"
            f"📅 Дата: {d.zfill(2)}.{m.zfill(2)}.{y}\n"
            f"🖥 Режим: {mode_text}\n\n"
            f"Теперь нажмите <b>▶️ Запустить бота</b>",
            reply_markup=get_main_keyboard(),
            parse_mode="HTML"
        )
        await state.clear()
        return

    # Изменение режима для существующего пользователя
    l = settings.get('login', '')
    pw = settings.get('password_enc', '')
    d = settings.get('day', '01')
    m = settings.get('month', '01')
    y = settings.get('year', '2026')

    save_user_settings(uid, l, pw, d, m, y, '', headless)

    await callback.answer(f"✅ Режим изменён: {mode_text}", show_alert=False)

    try:
        await callback.message.delete()
    except:
        pass

    await callback.message.answer(
        f"✅ <b>Режим изменён!</b>\n\n"
        f"Новый режим: {mode_text}",
        reply_markup=get_main_keyboard(),
        parse_mode="HTML"
    )
    await state.clear()


async def process_calendar(callback: types.CallbackQuery, state: FSMContext):
    data = callback.data;
    state_data = await state.get_data();
    settings = load_user_settings(callback.from_user.id)
    if data == "cal_cancel":
        await callback.answer("❌");
        await callback.message.delete()
        await callback.message.answer("🤖 <b>SABY BOT</b>", reply_markup=get_main_keyboard(), parse_mode="HTML")
        await state.clear();
        return
    if data == "cal_today":
        t = date.today();
        await callback.message.edit_text("📅 Выберите дату:", reply_markup=await create_calendar(t.year, t.month));
        await callback.answer();
        return
    if data.startswith("cal_prev_") or data.startswith("cal_next_"):
        p = data.split("_");
        y, m = int(p[2]), int(p[3])
        await callback.message.edit_text("📅 Выберите дату:", reply_markup=await create_calendar(y, m));
        await callback.answer();
        return
    if data.startswith("cal_select_"):
        p = data.split("_");
        y, m, d = str(p[2]), str(p[3]), str(p[4]);
        uid = callback.from_user.id
        if not settings or not settings.get('login'):
            await state.update_data(day=d.zfill(2), month=m.zfill(2), year=y)
            await callback.answer("✅");
            await callback.message.delete()
            await callback.message.answer("🖥 <b>Режим браузера:</b>", reply_markup=get_browser_mode_keyboard(),
                                          parse_mode="HTML")
            await state.set_state(SetupState.waiting_for_browser_mode);
            return

        l, pw, hl = settings.get('login', ''), settings.get('password_enc', ''), settings.get('headless', False)
        save_user_settings(uid, l, pw, d.zfill(2), m.zfill(2), y, '', hl)
        await callback.answer("✅");
        await callback.message.delete()
        await callback.message.answer(f"✅ <b>Дата:</b> {d}.{m}.{y}", reply_markup=get_main_keyboard(),
                                      parse_mode="HTML")
        await state.clear();
        return
    await callback.answer()


# Добавьте в секцию обработчиков (после process_calendar):

@dp.message.register(F.web_app_data)
async def handle_webapp_data(message: types.Message):
    """Обработка данных, отправленных из Mini App"""
    try:
        data = json.loads(message.web_app_data.data)
        user_id = message.from_user.id

        if data.get('action') == 'save_settings':
            # Сохраняем настройки из Mini App
            login = data.get('login')
            password = encrypt_password(data.get('password'))
            day = data.get('date', {}).get('day', '01')
            month = data.get('date', {}).get('month', '01')
            year = data.get('date', {}).get('year', str(date.today().year))
            headless = data.get('headless', False)

            save_user_settings(user_id, login, password, day, month, year, '', headless)

            await message.answer(
                f"✅ <b>Настройки сохранены!</b>\n"
                f"👤 Логин: <code>{login}</code>\n"
                f"📅 Дата: {day}.{month}.{year}\n"
                f"🖥 Режим: {'👁 Фоновый' if headless else '🖥 Видимый'}",
                reply_markup=get_main_keyboard_with_webapp(),
                parse_mode="HTML"
            )
            log_event('settings_saved_webapp', user_id)

        elif data.get('action') == 'save_comments':
            # Сохраняем комментарии из Mini App
            comments = data.get('comments', {})
            for stage, comment in comments.items():
                if stage in STAGES:
                    save_comment(user_id, stage, comment)

            await message.answer(
                "✅ <b>Комментарии обновлены!</b>",
                reply_markup=get_main_keyboard_with_webapp(),
                parse_mode="HTML"
            )
            log_event('comments_saved_webapp', user_id)

        elif data.get('action') == 'run_bot':
            # Запуск бота из Mini App
            await cmd_run(message)

        elif data.get('action') == 'stop_bot':
            # Остановка бота из Mini App
            await cmd_stop(message)

        elif data.get('action') == 'get_status':
            # Запрос статуса для отображения в Mini App
            settings = load_user_settings(user_id)
            is_running = user_id in active_threads and active_threads[user_id].is_alive()

            status = {
                'configured': bool(settings and settings.get('login')),
                'running': is_running,
                'settings': settings,
                'stats': get_stats() if user_id == get_admin_id() else None
            }

            # Отправляем данные обратно в Mini App через инлайн-кнопку
            # (или можно отправить сообщением с callback для парсинга)
            await message.answer(
                f"📊 <b>Статус:</b>\n"
                f"{'✅ Настроен' if status['configured'] else '❌ Не настроен'}\n"
                f"{'🔄 Работает' if status['running'] else '⏸ Остановлен'}",
                reply_markup=get_main_keyboard_with_webapp(),
                parse_mode="HTML"
            )

    except json.JSONDecodeError:
        await message.answer("❌ Ошибка обработки данных Mini App")
    except Exception as e:
        await message.answer(f"❌ Ошибка: {e}")
        logging.error(f"WebApp error: {e}")


# 🔥 ИСПРАВЛЕННЫЙ ЗАПУСК
async def cmd_run(message: types.Message, state: FSMContext = None):
    global bot
    try:
        settings = load_user_settings(message.from_user.id)
        if not settings or not settings.get('login'):
            await message.answer("❌ Сначала настройте: ⚙️ Настройки");
            return

        try:
            password = decrypt_password(settings['password_enc'])
            start_date = date(int(settings['year']), int(settings['month']), int(settings['day']))
            headless = settings.get('headless', False)
        except Exception as e:
            await message.answer(f"❌ Ошибка настроек: {e}"); return

        comments = load_comments(message.from_user.id)
        if message.from_user.id in active_threads and active_threads[message.from_user.id].is_alive():
            await message.answer("⚠️ Уже запущен!");
            return

        await message.answer("🔄 <b>Бот запущен!</b>\nЛоги ниже 👇", parse_mode="HTML")
        stop_event = threading.Event();
        stop_events[message.from_user.id] = stop_event
        loop = asyncio.get_running_loop()

        thread = threading.Thread(
            target=run_bot_task,
            args=(
            message.from_user.id, settings['login'], password, comments, start_date, headless, bot, loop, stop_event),
            daemon=True
        )
        thread.start();
        active_threads[message.from_user.id] = thread
    except Exception as e:
        await message.answer(f"❌ Ошибка: {e}")


async def cmd_stop(message: types.Message):
    if message.from_user.id in stop_events:
        stop_events[message.from_user.id].set();
        await message.answer("🛑 Остановлено")
    else:
        await message.answer("❌ Не запущен")


async def cmd_comments(message: types.Message):
    await message.answer("📝 Отправьте:\n<code>Этап: Текст</code>", parse_mode="HTML")


# ══════════════════════════════════════════════════════════════════
#  ГЛАВНЫЙ ЦИКЛ
# ══════════════════════════════════════════════════════════════════
async def main():
    global bot;
    init_db()
    bot = Bot(token=BOT_TOKEN);
    dp = Dispatcher(storage=MemoryStorage())

    dp.message.register(cmd_start, Command("start"))
    dp.message.register(cmd_sdadmin, Command("sdadmin"))
    dp.message.register(cmd_sd, Command("sd"))

    dp.message.register(process_admin_id, SetupState.waiting_for_admin_id)
    dp.callback_query.register(process_settings_confirm, F.data.in_({"settings_confirm_yes", "settings_confirm_no"}))
    dp.callback_query.register(process_settings_menu, F.data.in_(
        {"change_login", "change_password", "change_date", "change_browser", "settings_back"}))
    dp.callback_query.register(process_calendar, F.data.startswith("cal_"))

    dp.message.register(cmd_settings, F.text == "⚙️ Настройки")
    dp.message.register(cmd_run, F.text == "▶️ Запустить бота")
    dp.message.register(cmd_stop, F.text == "🛑 Стоп")
    dp.message.register(cmd_comments, F.text == "📝 Комментарии")

    dp.message.register(handle_admin_panel, F.text.in_(["📊 Статистика", "👥 Пользователи", "📋 Логи", "↩️ Назад"]))
    dp.message.register(process_login, SetupState.waiting_for_login)
    dp.message.register(process_password, SetupState.waiting_for_password)


    dp.callback_query.register(process_browser_mode, F.data.startswith("browser_"))
    saved_id = get_admin_id()
    print("🤖 Бот запущен...")
    print(f"📋 ADMIN_ID: {saved_id if saved_id else 'НЕ НАСТРОЕН'}")
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())