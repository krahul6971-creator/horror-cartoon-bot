import os
import json
import asyncio
import threading
import subprocess
import urllib.parse
import requests
import edge_tts
from flask import Flask
from google import genai
from telegram import Update
from telegram.ext import ApplicationBuilder, CommandHandler, MessageHandler, ContextTypes, filters

TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN", "")
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "")

app = Flask(__name__)

@app.route("/")
def home():
    return "2D Dynamic Horror Cartoon Bot is Live 24/7!"

def run_web():
    port = int(os.environ.get("PORT", 10000))
    app.run(host="0.0.0.0", port=port)

VOICE_TYPES = {
    "narrator": ("hi-IN-MadhurNeural", "-5%", "-3Hz"),
    "male_young": ("hi-IN-MadhurNeural", "+3%", "+3Hz"),
    "male_deep": ("hi-IN-MadhurNeural", "-2%", "-4Hz"),
    "male_old": ("hi-IN-MadhurNeural", "-12%", "-8Hz"),
    "female_young": ("hi-IN-SwaraNeural", "+3%", "+3Hz"),
    "female_ghost": ("hi-IN-SwaraNeural", "-10%", "-6Hz"),
    "female_old": ("hi-IN-SwaraNeural", "-12%", "-7Hz")
}

async def generate_tts(text, voice_type, out_path):
    voice, rate, pitch = VOICE_TYPES.get(voice_type.lower(), VOICE_TYPES["narrator"])
    communicate = edge_tts.Communicate(text, voice, rate=rate, pitch=pitch)
    await communicate.save(out_path)

def generate_cartoon_image(prompt, out_path):
    full_prompt = (
        f"2D Indian horror cartoon animation style like Autodraft AI, dark eerie atmosphere, "
        f"expressive animated characters with bold outlines, dynamic pose and lip movement, cinematic lighting, {prompt}"
    )
    encoded = urllib.parse.quote(full_prompt)
    url = f"https://image.pollinations.ai/prompt/{encoded}?width=1280&height=720&nologo=true&model=flux"
    r = requests.get(url, timeout=90)
    with open(out_path, "wb") as f:
        f.write(r.content)

def create_script(user_story_input):
    client = genai.Client(api_key=GEMINI_API_KEY)
    prompt = f"""
    User ne yeh story idea / prompt diya hai:
    "{user_story_input}"

    Ismein user ne jo bhi character names diye hain, WAHI EXACT character names use karke ek darawni aur suspenseful Hindi 2D cartoon horror kahani likho. Agar user ne naam nahi diye hain toh khud Indian names rakh lo.
    Sirf valid JSON list return karo (8 se 10 scenes), har scene mein yeh keys honi chahiye:
    - "character": bolne wale character ka exact naam (ya "Narrator")
    - "voice_type": inmein se koi ek chuno character ki age aur gender ke hisaab se: narrator / male_young / male_deep / male_old / female_young / female_ghost / female_old
    - "dialogue": Hindi mein natural aur darawna samvad (Devanagari script mein)
    - "visual": English mein detailed 2D cartoon scene description (character appearance, clothing, action, facial expression, and dark background)
    - "motion": zoom_in / zoom_out / pan_left / pan_right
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

def build_video(scenes, job_dir):
    os.makedirs(job_dir, exist_ok=True)
    clip_files = []
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    for idx, sc in enumerate(scenes):
        img_path = os.path.join(job_dir, f"img_{idx}.jpg")
        aud_path = os.path.join(job_dir, f"aud_{idx}.mp3")
        vid_path = os.path.join(job_dir, f"clip_{idx}.mp4")

        generate_cartoon_image(sc["visual"], img_path)
        loop.run_until_complete(generate_tts(sc["dialogue"], sc.get("voice_type", "narrator"), aud_path))

        probe = subprocess.check_output([
            "ffprobe", "-v", "error", "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1", aud_path
        ]).decode().strip()
        dur = max(float(probe) + 0.4, 2.5)
        frames = int(dur * 25)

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
            "-vf", f"scale=1600:900,{zp},format=yuv420p",
            "-c:v", "libx264", "-preset", "veryfast", "-r", "25",
            "-c:a", "aac", "-b:a", "128k", "-shortest", vid_path
        ], check=True)
        clip_files.append(vid_path)

    list_txt = os.path.join(job_dir, "list.txt")
    with open(list_txt, "w") as f:
        for c in clip_files:
            f.write(f"file '{os.path.abspath(c)}'\n")

    final_mp4 = os.path.join(job_dir, "horror_story.mp4")
    subprocess.run([
        "ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", list_txt,
        "-c", "copy", final_mp4
    ], check=True)
    return final_mp4

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "Namaste! Main 24/7 Live 2D Horror Cartoon Bot hoon.\n"
        "Aap koi bhi story aur apne pasand ke character names likh kar bhejein!\n"
        "Udaharan: 'Aryan, Neha aur Tantrik Baba ki bhootiya kothi ki kahani'\n"
        "Message bhejne ke baad aap phone lock kar sakte hain — video bankar yahan aa jayega!"
    )

async def handle_story(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_story = update.message.text.strip()
    chat_id = update.effective_chat.id
    msg_id = update.message.message_id
    await update.message.reply_text(
        "Aapke bataye character names ke saath 2D horror video banna shuru ho gaya hai!\n"
        "Ab aap mobile lock ya Telegram band kar sakte hain. Video taiyar hote hi yahan bhej diya jayega..."
    )

    def worker():
        try:
            job_dir = f"/tmp/job_{chat_id}_{msg_id}"
            scenes = create_script(user_story)
            video_file = build_video(scenes, job_dir)
            with open(video_file, "rb") as vf:
                requests.post(
                    f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendVideo",
                    data={"chat_id": chat_id, "caption": "2D Horror Cartoon Video Taiyar Hai!"},
                    files={"video": vf},
                    timeout=300
                )
        except Exception as e:
            requests.post(
                f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage",
                data={"chat_id": chat_id, "text": f"Error aaya: {str(e)}"}
            )

    threading.Thread(target=worker, daemon=True).start()

if __name__ == "__main__":
    threading.Thread(target=run_web, daemon=True).start()
    tg_app = ApplicationBuilder().token(TELEGRAM_TOKEN).build()
    tg_app.add_handler(CommandHandler("start", start))
    tg_app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_story))
    tg_app.run_polling()
