// Инициализация Telegram WebApp
const tg = window.Telegram.WebApp;
tg.expand(); // Развернуть на весь экран

// Тема оформления
document.documentElement.style.setProperty('--tg-theme-bg-color', tg.themeParams.bg_color || '#fff');
document.documentElement.style.setProperty('--tg-theme-text-color', tg.themeParams.text_color || '#000');
document.documentElement.style.setProperty('--tg-theme-button-color', tg.themeParams.button_color || '#2481cc');
document.documentElement.style.setProperty('--tg-theme-button-text-color', tg.themeParams.button_text_color || '#fff');

// Глобальные переменные
const STAGES = ["Определить объем работ", "Выполнение", "Сопровождение", "Доработка"];
const DEFAULT_COMMENTS = {
    "Определить объем работ": "Проработка БП клиента, анализ и формирование сметы",
    "Выполнение": "Формирование настроек по задаче клиента",
    "Сопровождение": "Клиенту настройки предоставлены, идет тестирование у клиента",
    "Доработка": "Предоставление информации для ОТК",
};

// === ТАБЫ ===
document.querySelectorAll('.tab-btn').forEach(btn => {
    btn.addEventListener('click', () => {
        document.querySelectorAll('.tab-btn').forEach(b => b.classList.remove('active'));
        document.querySelectorAll('.tab-content').forEach(c => c.classList.remove('active'));
        btn.classList.add('active');
        document.getElementById(btn.dataset.tab).classList.add('active');

        if (btn.dataset.tab === 'status') loadStatus();
    });
});

// === НАСТРОЙКИ ===
// Установка сегодняшней даты по умолчанию
document.getElementById('start-date').valueAsDate = new Date();

// Загрузка сохранённых настроек (если есть)
async function loadSettings() {
    // Можно запросить у бота через postMessage, если нужно
    // Пока используем localStorage для демо
    const saved = localStorage.getItem('saby_settings');
    if (saved) {
        const data = JSON.parse(saved);
        document.getElementById('login').value = data.login || '';
        document.getElementById('password').value = data.password || '';
        if (data.date) {
            document.getElementById('start-date').value = `${data.date.year}-${data.date.month.padStart(2,'0')}-${data.date.day.padStart(2,'0')}`;
        }
        if (data.headless !== undefined) {
            document.querySelector(`input[name="headless"][value="${data.headless}"]`).checked = true;
        }
    }
}

document.getElementById('save-settings').addEventListener('click', () => {
    const formData = {
        action: 'save_settings',
        login: document.getElementById('login').value.trim(),
        password: document.getElementById('password').value,
        date: {
            day: document.getElementById('start-date').value.split('-')[2],
            month: document.getElementById('start-date').value.split('-')[1],
            year: document.getElementById('start-date').value.split('-')[0]
        },
        headless: document.querySelector('input[name="headless"]:checked').value === 'true'
    };

    // Валидация
    if (!formData.login || !formData.password) {
        tg.showAlert('⚠️ Заполните логин и пароль!');
        return;
    }

    // Сохраняем локально для удобства
    localStorage.setItem('saby_settings', JSON.stringify(formData));

    // Отправляем данные боту
    tg.sendData(JSON.stringify(formData));
    // Или: tg.close(); // если нужно просто закрыть после отправки
});

// === КОММЕНТАРИИ ===
function renderComments() {
    const container = document.getElementById('comments-list');
    container.innerHTML = '';

    STAGES.forEach(stage => {
        const saved = localStorage.getItem(`saby_comment_${stage}`) || DEFAULT_COMMENTS[stage];

        const item = document.createElement('div');
        item.className = 'comment-item';
        item.innerHTML = `
            <label>${stage}</label>
            <textarea data-stage="${stage}">${saved}</textarea>
        `;
        container.appendChild(item);
    });
}

document.getElementById('save-comments').addEventListener('click', () => {
    const comments = {};
    document.querySelectorAll('#comments-list textarea').forEach(el => {
        comments[el.dataset.stage] = el.value.trim();
        localStorage.setItem(`saby_comment_${el.dataset.stage}`, el.value.trim());
    });

    tg.sendData(JSON.stringify({
        action: 'save_comments',
        comments: comments
    }));
});

// === СТАТУС И УПРАВЛЕНИЕ ===
function updateStatusBadge(running) {
    const badge = document.getElementById('status-badge');
    if (running) {
        badge.textContent = '🔄 Работает';
        badge.className = 'status-badge running';
    } else {
        badge.textContent = '⏸ Остановлен';
        badge.className = 'status-badge stopped';
    }
}

async function loadStatus() {
    // Запрашиваем статус у бота
    tg.sendData(JSON.stringify({ action: 'get_status' }));

    // Демо-данные (удалите в продакшене)
    document.getElementById('bot-status').innerHTML = '⏸ Бот остановлен';
    document.getElementById('bot-stats').innerHTML = `
        👥 Пользователей: 12<br>
        🚀 Запусков: 45<br>
        ✅ Задач обработано: 128
    `;
    updateStatusBadge(false);
}

document.getElementById('run-bot').addEventListener('click', () => {
    tg.showConfirm('Запустить обработку задач?', (confirmed) => {
        if (confirmed) {
            tg.sendData(JSON.stringify({ action: 'run_bot' }));
            updateStatusBadge(true);
        }
    });
});

document.getElementById('stop-bot').addEventListener('click', () => {
    tg.sendData(JSON.stringify({ action: 'stop_bot' }));
    updateStatusBadge(false);
});

document.getElementById('refresh-status').addEventListener('click', loadStatus);

// === ИНИЦИАЛИЗАЦИЯ ===
document.addEventListener('DOMContentLoaded', () => {
    loadSettings();
    renderComments();

    // Показываем главную кнопку в интерфейсе телеграм
    tg.MainButton.setText('💾 Сохранить и закрыть');
    tg.MainButton.onClick(() => {
        // Можно добавить дополнительную логику
        tg.close();
    });

    // Авто-сохранение при изменении полей (опционально)
    document.getElementById('settings-form').addEventListener('change', () => {
        // Дебаунс можно добавить при необходимости
    });
});

// Обработка сообщений от бота (если нужно двустороннее общение)
window.addEventListener('message', (event) => {
    if (event.origin !== 'https://web.telegram.org') return;

    try {
        const data = JSON.parse(event.data);
        if (data.type === 'status_update') {
            updateStatusBadge(data.running);
            if (data.stats) {
                document.getElementById('bot-stats').innerHTML = `
                    👥 Пользователей: ${data.stats.total_users}<br>
                    🚀 Запусков: ${data.stats.bot_starts}<br>
                    ✅ Задач: ${data.stats.tasks_processed}
                `;
            }
        }
    } catch (e) {
        console.error('Message error:', e);
    }
});