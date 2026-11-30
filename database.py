import time
from motor.motor_asyncio import AsyncIOMotorClient
from config import Config

client = AsyncIOMotorClient(Config.MONGO_URI)
db = client['restricted_saver_bot']
users_col = db['users']
settings_col = db['settings']

async def add_user(user_id):
    user_id = int(user_id)
    user = await users_col.find_one({"user_id": user_id})
    if not user:
        await users_col.insert_one({
            "user_id": user_id, 
            "premium": False, 
            "premium_expiry": 0,
            "daily_usage": 0,
            "last_reset": int(time.time())
        })

async def get_user(user_id):
    user_id = int(user_id)
    user = await users_col.find_one({"user_id": user_id})
    if user and user.get("premium"):
        if user["premium_expiry"] < int(time.time()):
            await users_col.update_one({"user_id": user_id}, {"$set": {"premium": False}})
            user["premium"] = False
    return user

async def set_premium(user_id, days):
    user_id = int(user_id)
    expiry = int(time.time()) + (days * 86400)
    await users_col.update_one({"user_id": user_id}, {"$set": {"premium": True, "premium_expiry": expiry}}, upsert=True)

async def check_and_update_limit(user_id, amount):
    user_id = int(user_id)
    user = await get_user(user_id)
    if user.get("premium"):
        return True, 0 # Unlimited
        
    current_time = int(time.time())
    last_reset = user.get("last_reset", 0)
    daily_usage = user.get("daily_usage", 0)
    
    # Reset limit after 24 hours
    if current_time - last_reset > 86400:
        daily_usage = 0
        await users_col.update_one({"user_id": user_id}, {"$set": {"daily_usage": 0, "last_reset": current_time}})
        
    if daily_usage + amount > Config.FREE_DAILY_LIMIT:
        return False, Config.FREE_DAILY_LIMIT - daily_usage
        
    await users_col.update_one({"user_id": user_id}, {"$inc": {"daily_usage": amount}})
    return True, Config.FREE_DAILY_LIMIT - (daily_usage + amount)

async def get_setting(user_id, key):
    user_id = int(user_id)
    doc = await settings_col.find_one({"user_id": user_id})
    return doc.get(key) if doc else None

async def set_setting(user_id, key, value):
    user_id = int(user_id)
    await settings_col.update_one({"user_id": user_id}, {"$set": {key: value}}, upsert=True)

async def remove_setting(user_id, key):
    user_id = int(user_id)
    await settings_col.update_one({"user_id": user_id}, {"$unset": {key: ""}})
