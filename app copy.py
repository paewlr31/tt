from flask import Flask, request, send_file, render_template, jsonify
import os
import time
import logging
import cv2
import numpy as np
from werkzeug.utils import secure_filename
import librosa
from moviepy.editor import ImageClip, AudioFileClip, concatenate_videoclips, VideoFileClip
import moviepy.video.fx.all as vfx

# Set up logging
logging.basicConfig(level=logging.DEBUG)

app = Flask(__name__)

UPLOAD_DIR = "uploads"
os.makedirs(UPLOAD_DIR, exist_ok=True)

ALLOWED_IMAGE = {'.jpg', '.jpeg', '.png', '.webp', '.bmp'}
ALLOWED_VIDEO = {'.mp4', '.mov', '.avi', '.mkv', '.webm'}

def ext(path):
    return os.path.splitext(path.lower())[1]

def is_image(path):
    return ext(path) in ALLOWED_IMAGE

def is_video(path):
    return ext(path) in ALLOWED_VIDEO

def remove_black_borders(img, tol=10):
    """
    Removes black borders (letterbox/pillarbox) from an image.
    tol: brightness threshold (0-255).
    """
    if len(img.shape) == 3:  # Color image
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    else:
        gray = img

    # Mask of non-black pixels
    mask = gray > tol
    if not np.any(mask):
        logging.warning("Image is entirely black after border removal")
        return img

    coords = np.argwhere(mask)
    y0, x0 = coords.min(axis=0)
    y1, x1 = coords.max(axis=0) + 1  # Slice exclusive
    cropped = img[y0:y1, x0:x1]
    logging.debug(f"Removed black borders: {img.shape[:2]} -> {cropped.shape[:2]}")
    return cropped

def fit_with_letterbox(path, target_w=1080, target_h=1920, duration=None):
    """
    Fits an image or video to 1080x1920 without stretching:
    1. Removes black borders.
    2. Scales to fit (width=1080 or height=1920, whichever is reached first).
    3. Adds black padding to reach 1080x1920.
    """
    target_ratio = target_w / target_h  # 9:16 = 0.5625

    if is_image(path):
        # Load and process image
        img = cv2.imread(path)
        if img is None:
            raise ValueError(f"Failed to load image: {path}")
        img = remove_black_borders(img)
        h, w = img.shape[:2]
        logging.debug(f"Image {path}: {w}x{h}, aspect ratio: {w/h:.2f}")

        # Calculate scaling factor to fit 1080x1920
        scale = min(target_w / w, target_h / h)
        new_w, new_h = int(w * scale), int(h * scale)
        if new_w == 0 or new_h == 0:
            raise ValueError(f"Invalid dimensions after scaling: {new_w}x{new_h}")

        # Resize while preserving aspect ratio
        resized = cv2.resize(img, (new_w, new_h), interpolation=cv2.INTER_LANCZOS4)
        logging.debug(f"Resized image: {new_w}x{new_h}")

        # Add black padding
        top = (target_h - new_h) // 2
        bottom = target_h - new_h - top
        left = (target_w - new_w) // 2
        right = target_w - new_w - left
        padded = cv2.copyMakeBorder(resized, top, bottom, left, right,
                                    cv2.BORDER_CONSTANT, value=[0, 0, 0])
        logging.debug(f"Padded image: {padded.shape[1]}x{padded.shape[0]}")

        # Save temporary image and create ImageClip
        tmp_path = os.path.join(UPLOAD_DIR, f"temp_{time.time()}_{os.path.basename(path)}")
        cv2.imwrite(tmp_path, padded)
        clip = ImageClip(tmp_path).set_duration(duration)
        return clip, tmp_path  # Return clip and temp path for cleanup

    else:
        # Load video and analyze a single frame for border removal
        v = VideoFileClip(path)
        frame = v.get_frame(0)
        frame_bgr = cv2.cvtColor(frame, cv2.COLOR_RGB2BGR)
        cropped = remove_black_borders(frame_bgr)
        ch, cw = cropped.shape[:2]
        logging.debug(f"Video {path}: {v.w}x{v.h}, cropped: {cw}x{ch}, aspect ratio: {cw/ch:.2f}")

        # Calculate scaling factor
        scale = min(target_w / cw, target_h / ch)
        new_w, new_h = int(cw * scale), int(ch * scale)
        if new_w == 0 or new_h == 0:
            raise ValueError(f"Invalid video dimensions after scaling: {new_w}x{new_h}")

        # Resize video
        v = v.resize((new_w, new_h))
        logging.debug(f"Resized video: {new_w}x{new_h}")

        # Add padding via fl_image
        def pad_frame(f):
            f_bgr = cv2.cvtColor(f, cv2.COLOR_RGB2BGR)
            top = (target_h - new_h) // 2
            bottom = target_h - new_h - top
            left = (target_w - new_w) // 2
            right = target_w - new_w - left
            padded = cv2.copyMakeBorder(f_bgr, top, bottom, left, right,
                                        cv2.BORDER_CONSTANT, value=[0, 0, 0])
            return cv2.cvtColor(padded, cv2.COLOR_BGR2RGB)

        clip = v.fl_image(pad_frame)
        logging.debug(f"Padded video: {target_w}x{target_h}")
        return clip, None  # No temp file for videos

def generate_tiktok(media_paths, audio_path, output_path="uploads/tiktok.mp4", remove_video_audio=True):
    try:
        # Analyze audio
        y, sr = librosa.load(audio_path, sr=None)
        tempo, beats = librosa.beat.beat_track(y=y, sr=sr)
        beat_times = librosa.frames_to_time(beats, sr=sr).tolist()

        audio_clip = AudioFileClip(audio_path)
        audio_duration = audio_clip.duration

        if not beat_times:
            beat_times = [i for i in range(0, int(max(1, audio_duration)))]
        if beat_times[-1] < audio_duration:
            beat_times.append(audio_duration)

        clips = []
        temp_files = []
        offsets = {}
        n = len(media_paths)

        for i in range(len(beat_times) - 1):
            start = beat_times[i]
            end = beat_times[i+1]
            duration = end - start
            src = media_paths[i % n]

            if is_image(src):
                clip, tmp_path = fit_with_letterbox(src, 1080, 1920, duration)
                if tmp_path:
                    temp_files.append(tmp_path)
            else:
                v = VideoFileClip(src)
                if remove_video_audio:
                    v = v.without_audio()

                offset = offsets.get(src, 0)
                if offset + duration > v.duration:
                    offset = 0
                sub = v.subclip(offset, min(offset + duration, v.duration))

                if sub.duration < duration:
                    sub = vfx.loop(sub, duration=duration)
                else:
                    sub = sub.set_duration(duration)

                clip, _ = fit_with_letterbox(src, 1080, 1920)
                clip = clip.subclip(0, sub.duration)
                offsets[src] = offset + duration

            clips.append(clip)

        final = concatenate_videoclips(clips, method="compose")
        final = final.set_audio(audio_clip)
        logging.debug(f"Final video size: {final.w}x{final.h}")

        final.write_videofile(output_path, fps=24, codec="libx264",
                              audio_codec="aac", threads=4, preset="medium")

        try:
            final.close()
        except Exception as e:
            logging.error(f"Error closing final clip: {e}")
        audio_clip.close()
        for c in clips:
            try:
                c.close()
            except Exception as e:
                logging.error(f"Error closing clip: {e}")

        # Clean up temporary image files
        for tmp_path in temp_files:
            try:
                os.remove(tmp_path)
            except Exception as e:
                logging.error(f"Error deleting temp file {tmp_path}: {e}")

        return output_path
    except Exception as e:
        raise

@app.route("/")
def index():
    return render_template("index.html")

@app.route("/generate", methods=["POST"])
def generate():
    try:
        files = request.files.getlist("videos")
        music = request.files.get("music")
        remove_audio = request.form.get("remove_video_audio") == "on"

        if not files or len(files) == 0:
            return jsonify(error="Dodaj przynajmniej 1 plik (zdjęcie lub wideo)."), 400
        if not music:
            return jsonify(error="Dodaj plik muzyczny."), 400

        saved_paths = []
        timestamp = int(time.time())
        for f in files:
            fn = f"{timestamp}_{secure_filename(f.filename)}"
            path = os.path.join(UPLOAD_DIR, fn)
            f.save(path)
            saved_paths.append(path)

        music_fn = f"{timestamp}_{secure_filename(music.filename)}"
        music_path = os.path.join(UPLOAD_DIR, music_fn)
        music.save(music_path)

        output_path = os.path.join(UPLOAD_DIR, f"tiktok_{timestamp}.mp4")
        generate_tiktok(saved_paths, music_path, output_path, remove_video_audio=remove_audio)

        return send_file(output_path, mimetype="video/mp4")
    except Exception as e:
        return jsonify(error=str(e)), 500

if __name__ == "__main__":
    app.run(debug=True)