import requests
import json
import time
import random
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
import logging
import os
import asyncio
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, ReplyKeyboardMarkup, KeyboardButton
from telegram.ext import Application, CommandHandler, MessageHandler, CallbackQueryHandler, ContextTypes, filters, ConversationHandler
from telegram.constants import ChatAction
#جدید
# --- تغییرات کلیدی: خواندن اطلاعات حساس از متغیرهای محیطی ---
BOT_TOKEN = os.environ.get("BOT_TOKEN")
PROXY_URL = os.environ.get("PROXY_URL")  # می‌تواند None باشد
# --------------------------------------------------------

# Enable logging
logging.basicConfig(
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    level=logging.INFO
)
logger = logging.getLogger(__name__)

# ============= Configuration =============
MAX_WORKERS = 10

CATEGORIES = [
    {'id': '5700', 'code': 'category-beauty', 'name_fa': '💄 آرایشی و بهداشتی (اصلی)'},
    {'id': '6486', 'code': 'category-face-and-body-cream', 'name_fa': '🧴 کرم صورت و بدن'},
    {'id': '6655', 'code': 'category-hair-care', 'name_fa': '💇‍♀️ مراقبت مو'},
    {'id': '5824', 'code': 'category-personal-care', 'name_fa': '✨ مراقبت شخصی'},
    {'id': '6162', 'code': 'category-perfume-all', 'name_fa': '🌸 عطر و ادکلن'},
    {'id': '6607', 'code': 'category-electrical-personal-care', 'name_fa': '⚡ لوازم برقی شخصی'},
]

HEADERS = {
    'authority': 'api.digikala.com',
    'accept': 'application/json, text/plain, */*',
    'accept-language': 'en-GB,en;q=0.9,fa-IR;q=0.8,fa;q=0.7,en-US;q=0.6',
    'origin': 'https://www.digikala.com',
    'referer': 'https://www.digikala.com/',
    'sec-ch-ua': '"Chromium";v="137", "Not/A)Brand";v="24"',
    'sec-ch-ua-mobile': '?1',
    'sec-ch-ua-platform': '"Android"',
    'sec-fetch-dest': 'empty',
    'sec-fetch-mode': 'cors',
    'sec-fetch-site': 'same-site',
    'user-agent': 'Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/137.0.0.0 Mobile Safari/537.36',
    'x-web-client': 'mobile',
    'x-web-client-id': 'web',
    'x-web-optimize-response': '1',
}

# ============= State Management =============
user_monitoring = {}
print_lock = threading.Lock()

# Conversation states
SELECT_CATEGORY, ENTER_DISCOUNT, ENTER_INTERVAL, MANAGE_MONITORING = range(4)

# ============= Helper Functions =============

def fetch_single_page(category, page_num, min_discount):
    """Fetch products from a single page with filtering based on discount."""
    category_id = category['id']
    category_code = category['code']
    category_name_fa = category['name_fa']

    base_url = f'https://api.digikala.com/v2/category/{category_id}/'
    base_params = {
        'categoryCode': category_code,
        'columns_per_page': '1',
        'seller_types[0]': 'digikala',
        'device_id': 'c7d6e3f2-dabb-497d-bc63-2a8d2bde2e0d',
        '_rch': '99bb5f0b657b',
        'page': page_num
    }

    time.sleep(random.uniform(0.5, 1.5))

    try:
        request_args = {
            'params': base_params,
            'headers': HEADERS,
            'timeout': 20
        }

        # --- اصلاح: فقط در صورت وجود پروکسی آن را اضافه کن ---
        if PROXY_URL:
            proxies = {
                'http': PROXY_URL,
                'https': PROXY_URL
            }
            request_args['proxies'] = proxies
        # ----------------------------------------------------

        response = requests.get(base_url, **request_args)

        if response.status_code != 200:
            logger.warning(f"Page {page_num}: Status code {response.status_code}")
            return [], 0

        data = response.json()
        widget_data = data.get('data', {}).get('widgets', [{}])[0].get('data', {})

        total_pages = 0
        if page_num == 1:
            total_pages = widget_data.get('pager', {}).get('total_pages', 1)

        product_list = widget_data.get('widgets', [])
        if not product_list:
            return [], total_pages

        filtered_products = []

        for item in product_list:
            if item.get('type') == 'product':
                product_data = item.get('data', {})
                default_variant = product_data.get('default_variant', {})
                seller = default_variant.get('seller', {})
                seller_name = seller.get('title', 'نامشخص')

                if seller.get('id') == 1 or "دیجی‌کالا" in seller_name:
                    discount = default_variant.get('price', {}).get('discount_percent', 0)

                    if discount > min_discount:
                        product_info = {
                            'id': product_data.get('id'),
                            'category_code': category_code,
                            'category_name': category_name_fa,
                            'title': product_data.get('title_fa', 'بدون عنوان'),
                            'seller': seller_name,
                            'price_toman': default_variant.get('price', {}).get('selling_price', 0) / 10,
                            'discount': discount,
                            'url': "https://www.digikala.com" + product_data.get('url', {}).get('uri', '')
                        }
                        filtered_products.append(product_info)

        return filtered_products, total_pages

    except requests.exceptions.ProxyError:
        logger.error(f"Page {page_num}: Proxy error")
        return [], 0
    except requests.exceptions.RequestException as e:
        logger.error(f"Page {page_num}: Network error: {e}")
        return [], 0
    except Exception as e:
        logger.error(f"Page {page_num}: Unknown error: {e}")
        return [], 0

def scrape_category(category, min_discount):
    """Scrape all products from a category with specified minimum discount."""
    logger.info(f"Starting scrape for {category['name_fa']} with {min_discount}% minimum discount")

    all_products = []

    # Fetch first page to get total pages
    page1_products, total_pages = fetch_single_page(category, 1, min_discount)
    all_products.extend(page1_products)

    # Fetch remaining pages in parallel
    if total_pages > 1:
        with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
            futures = [
                executor.submit(fetch_single_page, category, page, min_discount)
                for page in range(2, total_pages + 1)
            ]

            for future in futures:
                try:
                    products, _ = future.result()
                    all_products.extend(products)
                except Exception as e:
                    logger.error(f"Error in thread: {e}")

    # Sort by discount
    all_products.sort(key=lambda x: x.get('discount', 0), reverse=True)

    return all_products

def format_products_message(products, category_name, discount_threshold):
    """Format products into a readable message."""
    if not products:
        return f"❌ هیچ محصولی با تخفیف بیشتر از {discount_threshold}% یافت نشد."

    message = f"📊 نتایج برای {category_name}\n"
    message += f"درصد تخفیف حداقل: *بیشتر از* {discount_threshold}%\n"
    message += f"زمان: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n"
    message += f"تعداد محصولات: {len(products)}\n\n"
    message += "──────────────────────────────\n"

    for i, prod in enumerate(products[:10], 1):
        message += f"\n{i}. 🔴 *تخفیف {prod['discount']}%*\n"
        message += f"   📌 {prod['title'][:40]}...\n"
        message += f"   💰 {prod['price_toman']:.0f} تومان\n"
        message += f"   🔗 [لینک محصول]({prod['url']})\n"

    if len(products) > 10:
        message += f"\n... و {len(products) - 10} محصول دیگر (در فایل ضمیمه)"

    return message

# ============= Telegram Bot Commands =============

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Start command - show main menu."""
    user_id = update.effective_user.id

    keyboard = [
        [KeyboardButton("➕ افزودن اسکرپر جدید")],
        [KeyboardButton("👀 مشاهده اسکرپر های فعال")],
        [KeyboardButton("⚙️ تنظیمات")],
        [KeyboardButton("❌ توقف همه")],
    ]

    reply_markup = ReplyKeyboardMarkup(keyboard, resize_keyboard=True)

    await update.message.reply_text(
        "سلام! 👋\n\n"
        "به ربات اسکرپر دیجی‌کالا خوش آمدید.\n\n"
        "می‌توانید چندین دسته‌بندی را به صورت همزمان اسکرپر کنید.",
        reply_markup=reply_markup
    )

    return SELECT_CATEGORY

async def add_category(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Show category selection."""
    keyboard = []
    for i, category in enumerate(CATEGORIES):
        keyboard.append([InlineKeyboardButton(category['name_fa'], callback_data=f"cat_{i}")])

    keyboard.append([InlineKeyboardButton("❌ لغو", callback_data="cancel")])
    reply_markup = InlineKeyboardMarkup(keyboard)

    await update.message.reply_text(
        "لطفا دسته‌بندی مورد نظر را انتخاب کنید:",
        reply_markup=reply_markup
    )

    return SELECT_CATEGORY

async def category_selected(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Handle category selection."""
    query = update.callback_query
    await query.answer()

    if query.data == "cancel":
        await query.edit_message_text("❌ لغو شد.")
        return SELECT_CATEGORY

    cat_idx = int(query.data.split("_")[1])
    context.user_data['selected_category'] = CATEGORIES[cat_idx]

    await query.edit_message_text(
        f"✅ دسته‌بندی انتخاب شد: {CATEGORIES[cat_idx]['name_fa']}\n\n"
        f"لطفا حداقل درصد تخفیف را وارد کنید (0-100):"
    )

    return ENTER_DISCOUNT

async def discount_entered(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Handle discount input."""
    try:
        discount = int(update.message.text)
        if not (0 <= discount <= 100):
            await update.message.reply_text("❌ درصد باید بین 0 تا 100 باشد.")
            return ENTER_DISCOUNT

        context.user_data['min_discount'] = discount

        await update.message.reply_text(
            f"✅ درصد تخفیف: {discount}%\n\n"
            f"اکنون بازه زمانی را وارد کنید (برحسب ساعت).\n"
            f"مثال: 3 (ربات هر 3 ساعت بررسی می‌کند):"
        )

        return ENTER_INTERVAL
    except ValueError:
        await update.message.reply_text("❌ لطفا فقط عدد وارد کنید.")
        return ENTER_DISCOUNT

async def interval_entered(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Handle interval input and start monitoring."""
    try:
        interval_hours = int(update.message.text)
        if interval_hours <= 0:
            await update.message.reply_text("❌ ساعت باید عدد مثبت باشد.")
            return ENTER_INTERVAL

        user_id = update.effective_user.id
        category = context.user_data['selected_category']
        min_discount = context.user_data['min_discount']

        if user_id not in user_monitoring:
            user_monitoring[user_id] = {}

        category_code = category['code']

        # Store monitoring config
        user_monitoring[user_id][category_code] = {
            'category': category,
            'min_discount': min_discount,
            'interval_hours': interval_hours,
            'enabled': True,
            'last_check': None,
            'next_check': datetime.now(),
        }

        # Start monitoring job
        context.application.create_task(
            monitor_category(context, user_id, category_code)
        )

        status_msg = f"""
✅ *اسکرپر فعال شد!*

🏷️ دسته‌بندی: {category['name_fa']}
🔍 حداقل تخفیف: *بیشتر از* {min_discount}%
⏳ بازه بررسی: هر {interval_hours} ساعت
⏰ بررسی بعدی: {(datetime.now() + timedelta(hours=interval_hours)).strftime('%Y-%m-%d %H:%M:%S')}

برای مدیریت اسکرپر‌ها از منو استفاده کنید.
"""

        keyboard = [
            [KeyboardButton("➕ افزودن اسکرپر جدید")],
            [KeyboardButton("👀 مشاهده اسکرپر های فعال")],
            [KeyboardButton("⚙️ تنظیمات")],
            [KeyboardButton("❌ توقف همه")],
        ]
        reply_markup = ReplyKeyboardMarkup(keyboard, resize_keyboard=True)

        await update.message.reply_text(status_msg, reply_markup=reply_markup, parse_mode='Markdown')

        return SELECT_CATEGORY

    except ValueError:
        await update.message.reply_text("❌ لطفا فقط عدد وارد کنید.")
        return ENTER_INTERVAL

async def monitor_category(context: ContextTypes.DEFAULT_TYPE, user_id: int, category_code: str):
    """Background monitoring task for a category."""
    try:
        while True:
            if user_id not in user_monitoring or category_code not in user_monitoring[user_id]:
                break

            config = user_monitoring[user_id][category_code]

            if not config['enabled']:
                await asyncio.sleep(60)
                continue

            if datetime.now() >= config['next_check']:
                filename = ""
                try:
                    await context.bot.send_chat_action(user_id, ChatAction.TYPING)
                    products = scrape_category(config['category'], config['min_discount'])

                    message = format_products_message(
                        products,
                        config['category']['name_fa'],
                        config['min_discount']
                    )

                    await context.bot.send_message(
                        user_id,
                        message,
                        parse_mode='Markdown',
                        disable_web_page_preview=True
                    )

                    if products:
                        filename = f"DK_{config['category']['code']}_{datetime.now().strftime('%Y%m%d-%H%M%S')}.json"
                        
                        with open(filename, 'w', encoding='utf-8') as f:
                            json.dump(products, f, ensure_ascii=False, indent=4)

                        await context.bot.send_document(
                            chat_id=user_id,
                            document=open(filename, 'rb'),
                            caption=f"📄 فایل کامل نتایج برای {config['category']['name_fa']}\n"
                                    f"تعداد کل: {len(products)} محصول"
                        )

                    config['last_check'] = datetime.now()
                    config['next_check'] = datetime.now() + timedelta(hours=config['interval_hours'])

                except Exception as e:
                    logger.error(f"Error scraping for user {user_id}: {e}")
                    await context.bot.send_message(
                        user_id,
                        f"❌ خطا در بررسی {config['category']['name_fa']}: {str(e)}"
                    )
                finally:
                    if filename and os.path.exists(filename):
                        try:
                            os.remove(filename)
                        except Exception as e:
                            logger.error(f"Error removing file {filename}: {e}")

            await asyncio.sleep(60)

    except Exception as e:
        logger.error(f"Monitor task error for user {user_id}, category {category_code}: {e}")

async def view_monitoring(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Show active monitoring list."""
    user_id = update.effective_user.id

    if user_id not in user_monitoring or not user_monitoring[user_id]:
        await update.message.reply_text("⚠️ هیچ دسته‌بندی تحت اسکرپر نیست.")
        return SELECT_CATEGORY

    message = "📋 *دسته‌بندی‌های تحت اسکرپر:*\n\n"

    keyboard = []
    for cat_code, config in user_monitoring[user_id].items():
        status = "🟢 فعال" if config['enabled'] else "🔴 غیرفعال"
        next_check = config['next_check'].strftime('%H:%M:%S') if config['next_check'] else "نامشخص"

        message += f"*{config['category']['name_fa']}*\n"
        message += f"  وضعیت: {status}\n"
        message += f"  تخفیف: بیشتر از {config['min_discount']}%\n"
        message += f"  بازه: هر {config['interval_hours']} ساعت\n"
        message += f"  بررسی بعدی: {next_check}\n\n"

        keyboard.append([InlineKeyboardButton(
            f"{'⏸️ متوقف' if config['enabled'] else '▶️ شروع'} - {config['category']['name_fa']}",
            callback_data=f"toggle_{cat_code}"
        )])
        keyboard.append([InlineKeyboardButton(
            f"🗑️ حذف - {config['category']['name_fa']}",
            callback_data=f"delete_{cat_code}"
        )])

    keyboard.append([InlineKeyboardButton("❌ بستن", callback_data="close")])
    reply_markup = InlineKeyboardMarkup(keyboard)

    await update.message.reply_text(message, reply_markup=reply_markup, parse_mode='Markdown')

    return MANAGE_MONITORING

async def toggle_monitoring(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Toggle monitoring for a category."""
    query = update.callback_query
    await query.answer()

    user_id = query.from_user.id

    if query.data == "close":
        await query.delete_message()
        return SELECT_CATEGORY

    cat_code = query.data.split("_")[1]

    if user_id in user_monitoring and cat_code in user_monitoring[user_id]:
        user_monitoring[user_id][cat_code]['enabled'] = not user_monitoring[user_id][cat_code]['enabled']
        status = "✅ فعال شد" if user_monitoring[user_id][cat_code]['enabled'] else "⏸️ متوقف شد"

        await query.answer(status, show_alert=True)
        await view_monitoring(query, context)

    return MANAGE_MONITORING

async def delete_monitoring(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Delete monitoring for a category."""
    query = update.callback_query
    await query.answer()

    user_id = query.from_user.id
    cat_code = query.data.split("_")[1]

    if user_id in user_monitoring and cat_code in user_monitoring[user_id]:
        del user_monitoring[user_id][cat_code]
        await query.answer("🗑️ حذف شد", show_alert=True)
        await view_monitoring(query, context)

    return MANAGE_MONITORING

async def stop_all(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Stop all monitoring for the user."""
    user_id = update.effective_user.id

    if user_id in user_monitoring:
        count = len(user_monitoring[user_id])
        user_monitoring[user_id].clear()
        await update.message.reply_text(f"❌ {count} اسکرپر متوقف شد.")
    else:
        await update.message.reply_text("⚠️ هیچ اسکرپری فعال نیست.")

    return SELECT_CATEGORY

async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Cancel the conversation."""
    await update.message.reply_text("❌ لغو شد.")
    return SELECT_CATEGORY

def main():
    """Start the bot."""
    
    # --- اصلاح: بررسی وجود توکن قبل از اجرای ربات ---
    if not BOT_TOKEN:
        logger.critical("FATAL: BOT_TOKEN environment variable not set! Bot cannot start.")
        return
    
    if not PROXY_URL:
        logger.warning("WARNING: PROXY_URL environment variable not set. Bot will run without proxy.")
    else:
        logger.info("Proxy is configured.")
    # --------------------------------------------------

    # Create the Application
    application = Application.builder().token(BOT_TOKEN).build()

    # Add handlers
    conv_handler = ConversationHandler(
        entry_points=[CommandHandler("start", start)],
        states={
            SELECT_CATEGORY: [
                MessageHandler(filters.Regex("^➕ افزودن اسکرپر جدید$"), add_category),
                MessageHandler(filters.Regex("^👀 مشاهده اسکرپر های فعال$"), view_monitoring),
                MessageHandler(filters.Regex("^❌ توقف همه$"), stop_all),
                CallbackQueryHandler(category_selected, pattern="^cat_"),
                CallbackQueryHandler(category_selected, pattern="^cancel$"),
            ],
            ENTER_DISCOUNT: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, discount_entered),
            ],
            ENTER_INTERVAL: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, interval_entered),
            ],
            MANAGE_MONITORING: [
                CallbackQueryHandler(toggle_monitoring, pattern="^toggle_"),
                CallbackQueryHandler(delete_monitoring, pattern="^delete_"),
                CallbackQueryHandler(toggle_monitoring, pattern="^close$"),
            ],
        },
        fallbacks=[CommandHandler("cancel", cancel)],
    )

    application.add_handler(conv_handler)

    # Start the Bot
    logger.info("Bot started")
    application.run_polling()

if __name__ == '__main__':
    main()
