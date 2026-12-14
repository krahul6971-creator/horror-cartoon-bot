import os
import re
import time
import json
import random
import asyncio
import threading
import subprocess
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
import requests
import edge_tts
from flask import Flask
from google import genai
from telegram import Update
from telegram.ext import ApplicationBuilder, CommandHandler, MessageHandler, ContextTypes, filters

TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN", "")
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "")
RENDER_URL = os.environ.get("RENDER_EXTERNAL_URL", "")

app = Flask(__name__)

@app.route("/")
def home():
    return "All-Style AI Video Story Bot is Live 24/7!"

def run_web():
    port = int(os.environ.get("PORT", 10000))
    app.run(host="0.0.0.0", port=port)

def keep_alive():
    while True:
        time.sleep(600)
        if RENDER_URL:
            try:
                requests.get(RENDER_URL, timeout=10)
            except Exception:
                pass

VOICE_TYPES = {
    "narrator": ("hi-IN-MadhurNeural", "-4%", "-2Hz"),
    "male_young": ("hi-IN-MadhurNeural", "+3%", "+3Hz"),
    "male_deep": ("hi-IN-MadhurNeural", "-2%", "-4Hz"),
    "male_old": ("hi-IN-MadhurNeural", "-12%", "-8Hz"),
    "female_young": ("hi-IN-SwaraNeural", "+3%", "+3Hz"),
    "female_ghost": ("hi-IN-SwaraNeural", "-10%", "-6Hz"),
    "female_old": ("hi-IN-SwaraNeural", "-12%", "-7Hz")
}

def extract_minutes(text):
    match = re.search(r'(\d+(?:\.\d+)?)\s*(?:min|minute|minutes|मिनट)', text.lower())
    if match:
        mins = float(match.group(1))
        return max(0.5, min(mins, 10.0))
    return 1.0

def update_status(chat_id, status_msg_id, text):
    try:
        requests.post(
            f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/editMessageText",
            data={"chat_id": chat_id, "message_id": status_msg_id, "text": text},
            timeout=10
        )
    except Exception:
        pass

async def generate_tts(text, voice_type, out_path):
    voice, rate, pitch = VOICE_TYPES.get(voice_type.lower(), VOICE_TYPES["narrator"])
    for attempt in range(3):
        try:
            communicate = edge_tts.Communicate(text, voice, rate=rate, pitch=pitch)
            await communicate.save(out_path)
            if os.path.exists(out_path) and os.path.getsize(out_path) > 500:
                return
        except Exception:
            await asyncio.sleep(1.5 * (attempt + 1))

    # Fallback: Google Translate Free Hindi TTS + FFmpeg pitch modulation (never fails)
    raw_mp3 = out_path + ".raw.mp3"
    encoded_txt = urllib.parse.quote(text[:200])
    tts_url = f"https://translate.google.com/translate_tts?ie=UTF-8&q={encoded_txt}&tl=hi&client=tw-ob"
    r = requests.get(tts_url, headers={"User-Agent": "Mozilla/5.0"}, timeout=20)
    with open(raw_mp3, "wb") as f:
        f.write(r.content)

    vt = voice_type.lower()
    if "male_old" in vt or "ghost" in vt:
        af = "asetrate=24000*0.85,aresample=24000,atempo=1.08"
    elif "male" in vt or "narrator" in vt:
        af = "asetrate=24000*0.90,aresample=24000,atempo=1.08"
    else:
        af = "asetrate=24000*1.06,aresample=24000,atempo=0.98"

    subprocess.run(["ffmpeg", "-y", "-i", raw_mp3, "-af", af, out_path], check=True)
    if os.path.exists(raw_mp3):
        os.remove(raw_mp3)

def generate_styled_image(art_style, scene_visual, out_path):
    full_prompt = (
        f"{art_style}, expressive characters, cinematic lighting, high quality, {scene_visual}"
    )
    encoded = urllib.parse.quote(full_prompt)
    seed = random.randint(1, 999999)
    urls = [
        f"https://image.pollinations.ai/prompt/{encoded}?width=1280&height=720&nologo=true&seed={seed}&model=flux",
        f"https://image.pollinations.ai/prompt/{encoded}?width=1280&height=720&nologo=true&seed={seed+1}&model=turbo"
    ]
    for u in urls:
        try:
            r = requests.get(u, timeout=35)
            if r.status_code == 200 and len(r.content) > 5000:
                with open(out_path, "wb") as f:
                    f.write(r.content)
                return
        except Exception:
            continue
    subprocess.run([
        "ffmpeg", "-y", "-f", "lavfi", "-i", "color=c=0x1a1a2e:s=1280x720:d=1",
        "-frames:v", "1", out_path
    ], check=True)

def create_script(user_story_input, target_minutes):
    client = genai.Client(api_key=GEMINI_API_KEY)
    num_scenes = max(5, int(target_minutes * 6))
    words_per_scene = 22
    prompt = f"""
    User ne yeh video story request di hai:
    "{user_story_input}"

    Nirdesh (Instructions):
    1. User ne jo bhi visual style manga hai (jaise Studio Ghibli cozy anime art, 2D Indian horror cartoon, realistic Indian TV serial / Bollywood movie drama, 3D Pixar animation, ya koi aur style), use pehchano. Agar style nahi likha hai toh kahani ke mood ke hisaab se best visual style chuno.
    2. User ne jo bhi character names diye hain, WAHI EXACT character names use karo. Agar naam nahi diye hain toh natural Indian names rakh lo.
    3. Kahani ka genre bilkul user ke prompt jaisa rakho.
    4. Kahani ki total lambai lagbhag {target_minutes} minute honi chahiye. Iske liye bilkul {num_scenes} scenes likho, aur har scene ka dialogue lagbhag {words_per_scene} se 28 Hindi shabdon ka rakho.

    Sirf valid JSON object return karo jisme 2 keys hon:
    - "art_style": English mein ek detailed visual style prompt jo har scene par lagega
    - "scenes": {num_scenes} objects ki list, har scene mein:
      * "character": bolne wale character ka exact naam (ya "Narrator")
      * "voice_type": narrator / male_young / male_deep / male_old / female_young / female_ghost / female_old
      * "dialogue": Hindi mein natural samvad (Devanagari script mein, lagbhag {words_per_scene} words)
      * "visual": English mein detailed scene description (character appearance, action, expression, setting)
      * "motion": zoom_in / zoom_out / pan_left / pan_right
    """
    resp = client.models.generate_content(
        model="gemini-3.5-flash-lite",
        contents=prompt
    )
    raw = resp.text.strip()
    if raw.startswith("```"):
        raw = raw.split("```")[1]
        if raw.startswith("json"):
            raw = raw[4:]
    return json.loads(raw.strip())

def process_single_scene(args):
    idx, sc, art_style, job_dir = args
    img_path = os.path.join(job_dir, f"img_{idx}.jpg")
    aud_path = os.path.join(job_dir, f"aud_{idx}.mp3")
    vid_path = os.path.join(job_dir, f"clip_{idx}.mp4")

    generate_styled_image(art_style, sc["visual"], img_path)

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    loop.run_until_complete(generate_tts(sc["dialogue"], sc.get("voice_type", "narrator"), aud_path))
    loop.close()

    probe = subprocess.check_output([
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", aud_path
    ]).decode().strip()
    dur = max(float(probe) + 0.3, 2.5)
    frames = int(dur * 24)

    motion = sc.get("motion", "zoom_in")
    if motion == "zoom_out":
        zp = f"zoompan=z='if(lte(zoom,1.0),1.15,max(1.001,zoom-0.0012))':d={frames}:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s=1280x720"
    elif motion == "pan_left":
        zp = f"zoompan=z=1.12:d={frames}:x='if(lte(on,1),iw*0.1,max(0,x-1.2))':y='ih/2-(ih/zoom/2)':s=1280x720"
    elif motion == "pan_right":
        zp = f"zoompan=z=1.12:d={frames}:x='min(iw*0.1,x+1.2)':y='ih/2-(ih/zoom/2)':s=1280x720"
    else:
        zp = f"zoompan=z='min(zoom+0.0012,1.18)':d={frames}:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s=1280x720"

    subprocess.run([
        "ffmpeg", "-y", "-loop", "1", "-i", img_path, "-i", aud_path,
        "-vf", f"scale=1440:810,{zp},format=yuv420p",
        "-c:v", "libx264", "-preset", "ultrafast", "-crf", "26", "-r", "24",
        "-c:a", "aac", "-b:a", "128k", "-shortest", vid_path
    ], check=True)

    os.remove(img_path)
    os.remove(aud_path)
    return idx, vid_path

def build_video(script_data, job_dir, chat_id, status_msg_id):
    os.makedirs(job_dir, exist_ok=True)
    art_style = script_data.get("art_style", "2D cinematic animation style")
    scenes = script_data.get("scenes", [])
    total = len(scenes)
    tasks = [(idx, sc, art_style, job_dir) for idx, sc in enumerate(scenes)]
    results = []
    done = 0

    with ThreadPoolExecutor(max_workers=2) as executor:
        for res in executor.map(process_single_scene, tasks):
            results.append(res)
            done += 1
            rem_secs = max(10, (total - done) * 8)
            update_status(
                chat_id, status_msg_id,
                f"🎨 Step 2/4: Scenes aur awaaz ban rahi hai ({done}/{total} taiyar)...\n"
                f"⏱️ Lagbhag {rem_secs} second aur lagenge..."
            )

    update_status(
        chat_id, status_msg_id,
        "🎬 Step 3/4: Sabhi scenes ko jod kar final video banaya ja raha hai (~10 sec)..."
    )

    results.sort(key=lambda x: x[0])
    clip_files = [r[1] for r in results]

    list_txt = os.path.join(job_dir, "list.txt")
    with open(list_txt, "w") as f:
        for c in clip_files:
            f.write(f"file '{os.path.abspath(c)}'\n")

    final_mp4 = os.path.join(job_dir, "story_video.mp4")
    subprocess.run([
        "ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", list_txt,
        "-c", "copy", final_mp4
    ], check=True)
    return final_mp4

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "Namaste! Main All-Style AI Video Story Bot hoon (24/7 Active).\n"
        "Aap kisi bhi style, kitne bhi minute aur apne character names ke saath kahani banwa sakte hain!\n\n"
        "Udaharan:\n"
        "• 0.5 minute ki kahani 2D horror cartoon style mein: Aryan aur Neha\n"
        "• 2 minute ki kahani Ghibli cozy art style mein: Aarav aur Meera ki pahadon wali sham\n"
        "• 2 minute ki kahani TV serial drama style mein: Kabir aur Priya ka raaz"
    )

async def handle_story(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_story = update.message.text.strip()
    target_mins = extract_minutes(user_story)
    chat_id = update.effective_chat.id
    msg_id = update.message.message_id
    est_time = round(target_mins * 1.5, 1)

    status_msg = await update.message.reply_text(
        f"⏳ Step 1/4: Aapke bataye style mein ~{target_mins:g} minute ki kahani aur dialogues likhe ja rahe hain...\n"
        f"⏱️ Kul samay: lagbhag {est_time:g} minute (aap phone lock kar sakte hain)"
    )
    status_msg_id = status_msg.message_id

    def worker():
        job_dir = f"/tmp/job_{chat_id}_{msg_id}"
        try:
            script_data = create_script(user_story, target_mins)
            total_sc = len(script_data.get("scenes", []))
            update_status(
                chat_id, status_msg_id,
                f"🎨 Step 2/4: Kahani taiyar! Ab {total_sc} scenes aur awaaz ban rahi hai (0/{total_sc})..."
            )
            video_file = build_video(script_data, job_dir, chat_id, status_msg_id)
            update_status(chat_id, status_msg_id, "📤 Step 4/4: Video Telegram par bheja ja raha hai...")
            with open(video_file, "rb") as vf:
                requests.post(
                    f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendVideo",
                    data={"chat_id": chat_id, "caption": f"✅ {target_mins:g} Minute AI Story Video Taiyar Hai!"},
                    files={"video": vf},
                    timeout=300
                )
            update_status(chat_id, status_msg_id, f"✅ Poora hua! {target_mins:g} minute ka video neeche bhej diya gaya hai.")
        except Exception as e:
            requests.post(
                f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage",
                data={"chat_id": chat_id, "text": f"❌ Error aaya: {str(e)}"}
            )
        finally:
            subprocess.run(["rm", "-rf", job_dir])

    threading.Thread(target=worker, daemon=True).start()

if __name__ == "__main__":
    threading.Thread(target=run_web, daemon=True).start()
    threading.Thread(target=keep_alive, daemon=True).start()
    tg_app = ApplicationBuilder().token(TELEGRAM_TOKEN).build()
    tg_app.add_handler(CommandHandler("start", start))
    tg_app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_story))
    tg_app.run_polling()
