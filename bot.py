import os
import asyncio
import time
import re
from pyrogram import Client, filters
from pyrogram.errors import FloodWait, ChatForbidden, ChannelPrivate, ChatForwardsRestricted, ChannelInvalid
from config import Config
from database import *

# Initialize Clients
app = Client(
    "saver_bot", 
    api_id=Config.API_ID, 
    api_hash=Config.API_HASH, 
    bot_token=Config.BOT_TOKEN,
    flood_sleep_threshold=60
)
userbot = Client(
    "saver_userbot", 
    api_id=Config.API_ID, 
    api_hash=Config.API_HASH, 
    session_string=Config.SESSION_STRING,
    flood_sleep_threshold=60
)

active_tasks = {}

def parse_link(link: str):
    # FIXED: Strict Regex for Private Link (c/...) handling -100 double bug
    private_match = re.match(r"https?://t\.me/c/(\d+)/(\d+)(?:-(\d+))?", link)
    if private_match:
        chat_str = private_match.group(1)
        # Check if it already starts with 100 to avoid double -100
        if chat_str.startswith("100"):
            chat = int(f"-{chat_str}")
        else:
            chat = int(f"-100{chat_str}")
            
        start = int(private_match.group(2))
        end = int(private_match.group(3)) if private_match.group(3) else start
        return chat, start, end
        
    # Strict Regex for Public Link
    public_match = re.match(r"https?://t\.me/([a-zA-Z0-9_]+)/(\d+)(?:-(\d+))?", link)
    if public_match:
        chat = public_match.group(1)
        start = int(public_match.group(2))
        end = int(public_match.group(3)) if public_match.group(3) else start
        return chat, start, end
        
    return None, None, None

async def modify_caption(user_id, original_caption):
    caption = original_caption or ""
    replace_rules = await get_setting(user_id, "replace") or {}
    for old, new in replace_rules.items():
        caption = caption.replace(old, new)
        
    delete_rules = await get_setting(user_id, "delete") or []
    for word in delete_rules:
        caption = caption.replace(word, "")
        
    footer = await get_setting(user_id, "footer")
    if footer:
        caption += f"\n\n{footer}"
    return caption

async def process_media(client, message, chat_id, msg_id, target_chat):
    max_retries = 3
    for attempt in range(max_retries):
        try:
            msg = await userbot.get_messages(chat_id, msg_id)
            if not msg or msg.empty or msg.service:
                return False

            caption_above = await get_setting(message.from_user.id, "caption_above")
            caption = await modify_caption(message.from_user.id, msg.caption)

            try:
                if msg.media_group_id:
                    media_group = await userbot.get_media_group(chat_id, msg_id)
                    if media_group[0].id != msg.id:
                        return False  # Skip duplicates in group
                    
                    log_msgs = await userbot.copy_media_group(Config.LOG_CHANNEL, chat_id, msg.id)
                    if log_msgs and len(log_msgs) > 0:
                        if caption_above and caption:
                            await client.send_message(target_chat, caption)
                        await client.copy_media_group(target_chat, Config.LOG_CHANNEL, log_msgs[0].id)
                    return True
                else:
                    log_msg = await userbot.copy_message(Config.LOG_CHANNEL, chat_id, msg_id)
                    if caption_above and caption:
                        await client.send_message(target_chat, caption)
                        caption = "" 
                    await client.copy_message(
                        chat_id=target_chat,
                        from_chat_id=Config.LOG_CHANNEL,
                        message_id=log_msg.id,
                        caption=caption
                    )
                    return True

            except ChatForwardsRestricted:
                # Fallback for restricted content
                file_path = await userbot.download_media(msg)
                if msg.media_group_id:
                    return False 
                else:
                    if msg.video:
                        await client.send_video(target_chat, file_path, caption=caption)
                    elif msg.photo:
                        await client.send_photo(target_chat, file_path, caption=caption)
                    elif msg.document:
                        await client.send_document(target_chat, file_path, caption=caption)
                    elif msg.audio:
                        await client.send_audio(target_chat, file_path, caption=caption)
                    
                    if os.path.exists(file_path):
                        os.remove(file_path)
                    return True

        except FloodWait as e:
            wait_time = e.value
            print(f"FloodWait encountered! Waiting for {wait_time} seconds. Retry {attempt+1}/{max_retries}")
            await asyncio.sleep(wait_time)
            continue # RETRY SAME MESSAGE
            
        except (ChatForbidden, ChannelPrivate, ChannelInvalid):
            # CHANNEL_INVALID handled explicitly here
            return False
            
        except Exception as e:
            print(f"Error in processing media: {e}")
            return False
            
    return False # Failed after max retries

# --- Commands ---
@app.on_message(filters.command("start"))
async def start(client, message):
    await add_user(message.from_user.id)
    text = f"👋 **HI {message.from_user.first_name}**\n\n"
    text += "**I CAN SAVE PUBLIC RESTRICTED CHANNEL CONTENT**\n\n"
    text += "**Send link like:**\n`https://t.me/ChannelName/101-120`\n\n"
    text += "• **Max 5000 posts**"
    await message.reply(text)

@app.on_message(filters.command("premium"))
async def premium(client, message):
    user = await get_user(message.from_user.id)
    if user and user.get("premium"):
        expiry = user["premium_expiry"]
        remaining = int((expiry - time.time()) / 86400)
        await message.reply(f"🚀 **Premium Active**\n⏳ **Remaining: {remaining} days**")
    else:
        await message.reply("❌ **Aapke paas active premium nahi hai.**\nContact owner to buy.")

@app.on_message(filters.command("stop"))
async def stop(client, message):
    user_id = message.from_user.id
    if user_id in active_tasks and active_tasks[user_id] == "running":
        active_tasks[user_id] = "stopped" 
        await message.reply("⏹️ **Stopping the process...**")
    else:
        await message.reply("❌ **Koi process nahi chal raha hai.**")

@app.on_message(filters.command("set_chat") & filters.private)
async def set_chat(client, message):
    if len(message.command) < 2:
        return await message.reply("Usage: `/set_chat @username` ya `/set_chat -100123456`")
    target = message.command[1]
    
    try:
        # VALIDATION: Check if chat exists before saving
        chat_obj = await userbot.get_chat(target)
        await set_setting(message.from_user.id, "target_chat", chat_obj.id)
        await message.reply(f"✅ Target chat set to: **{chat_obj.title}** (`{chat_obj.id}`)")
    except Exception as e:
        await message.reply(f"❌ **Invalid Chat!** Make sure userbot is a member of this chat.\nError: `{e}`")

@app.on_message(filters.command("remove_chat"))
async def remove_chat(client, message):
    await remove_setting(message.from_user.id, "target_chat")
    await message.reply("✅ Target chat removed. Ab files aapke DM mein aayengi.")

@app.on_message(filters.command("caption_above"))
async def caption_above(client, message):
    current = await get_setting(message.from_user.id, "caption_above")
    if current:
        await remove_setting(message.from_user.id, "caption_above")
        await message.reply("✅ Caption-above disabled.")
    else:
        await set_setting(message.from_user.id, "caption_above", True)
        await message.reply("✅ Caption-above enabled.")

@app.on_message(filters.command("set_replace"))
async def set_replace(client, message):
    if len(message.command) < 3:
        return await message.reply("Usage: `/set_replace old_text new_text`")
    old, new = message.command[1], message.command[2]
    rules = await get_setting(message.from_user.id, "replace") or {}
    rules[old] = new
    await set_setting(message.from_user.id, "replace", rules)
    await message.reply(f"✅ Replace rule added: `{old}` -> `{new}`")

@app.on_message(filters.command("remove_replace"))
async def remove_replace(client, message):
    await remove_setting(message.from_user.id, "replace")
    await message.reply("✅ Saare replace rules hata diye gaye.")

@app.on_message(filters.command("set_delete"))
async def set_delete(client, message):
    if len(message.command) < 2:
        return await message.reply("Usage: `/set_delete text_to_remove`")
    word = message.command[1]
    rules = await get_setting(message.from_user.id, "delete") or []
    rules.append(word)
    await set_setting(message.from_user.id, "delete", rules)
    await message.reply(f"✅ Delete rule added: `{word}`")

@app.on_message(filters.command("remove_delete"))
async def remove_delete(client, message):
    await remove_setting(message.from_user.id, "delete")
    await message.reply("✅ Saare delete rules hata diye gaye.")

@app.on_message(filters.command("set_footer"))
async def set_footer(client, message):
    if len(message.command) < 2:
        return await message.reply("Usage: `/set_footer your text`")
    footer = " ".join(message.command[1:])
    await set_setting(message.from_user.id, "footer", footer)
    await message.reply(f"✅ Footer set: `{footer}`")

@app.on_message(filters.command("remove_footer"))
async def remove_footer(client, message):
    await remove_setting(message.from_user.id, "footer")
    await message.reply("✅ Footer remove ho gaya.")

@app.on_message(filters.command("reset_limit"))
async def reset_limit(client, message):
    await message.reply("🔄 Daily limit reset ho gayi.")

@app.on_message(filters.command("add_premium") & filters.user(Config.OWNER_ID))
async def add_premium(client, message):
    if Config.OWNER_ID == 0:
        return await message.reply("❌ OWNER_ID set nahi hai environment variables mein.")
    try:
        args = message.text.split()
        if len(args) < 3:
            return await message.reply("Usage: `/add_premium user_id days`")
        user_id = int(args[1])
        days = int(args[2])
        await set_premium(user_id, days)
        await message.reply(f"✅ User `{user_id}` ko `{days}` din ka premium diya gaya.")
        await client.send_message(user_id, f"🎁 **Congratulations!** Aapko `{days}` din ka premium mil gaya hai.")
    except Exception as e:
        await message.reply(f"Error: {e}")

# --- Main Link Handler ---
@app.on_message(filters.text & filters.private & filters.regex(r"https?://t\.me/"))
async def link_handler(client, message):
    if message.text.startswith("/"): 
        return
        
    user_id = int(message.from_user.id)
    link = message.text.strip()
    chat, start, end = parse_link(link)
    
    if not chat:
        return await message.reply("❌ Invalid link format. Please check the link and try again.")
    
    # VALIDATION: Check channel access before starting loop
    status_msg = await message.reply("🔍 **Checking channel access...**")
    try:
        await userbot.get_chat(chat)
    except Exception as e:
        return await status_msg.edit(f"❌ **Cannot access channel!** Make sure the link is correct and userbot can access it.\nError: `{e}`")
        
    target_chat = await get_setting(user_id, "target_chat") or user_id
    await status_msg.edit(f"⏳ **Processing:** `{chat}` from `{start}` to `{end}`\n\n*Use `/stop` to halt.*")
    
    active_tasks[user_id] = "running"
    count = 0
    total = end - start + 1

    for msg_id in range(start, end + 1):
        if active_tasks.get(user_id) == "stopped":
            await status_msg.edit(f"⏹️ **Stopped by user.**\nSaved `{count}` files.")
            del active_tasks[user_id]
            return

        success = await process_media(client, message, chat, msg_id, target_chat)
        if success: 
            count += 1
            if count % 10 == 0:
                await status_msg.edit(f"⏳ **Processing:** `{count}/{total}` files saved...")
        
        await asyncio.sleep(1.5)
    
    if user_id in active_tasks:
        del active_tasks[user_id]
    await status_msg.edit(f"✅ **Done!** `{count}` files successfully saved to target chat.")

async def main():
    if Config.LOG_CHANNEL == 0:
        print("⚠️ WARNING: LOG_CHANNEL is not set! Files might fail to copy.")
    if Config.OWNER_ID == 0:
        print("⚠️ WARNING: OWNER_ID is not set! Premium commands will not work.")
        
    print("Starting Userbot...")
    await userbot.start()
    print("Starting Bot...")
    await app.start()
    print("✅ Bot is running successfully! Do not close this window.")
    await asyncio.Event().wait()

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
