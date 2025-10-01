from flask import Flask, request, send_file, render_template
import os
import shutil
import librosa
from moviepy.editor import ImageClip, AudioFileClip, concatenate_videoclips

app = Flask(__name__)

#muzyka - list piosenek, mozna słuchac i patrzec
#wybieramy muzyke (dodaj)
#mozna wybrac własna z komputera lub z biblioteki
#bierze z pliku muzyke uploads/music narazie bo nie ma bazy danych,
#zdejcia/filmy z komputera wiec nie ma znaczenia

#wybieramy z komputera pliki filmowe lub zdjecia
#tutaj trzeba decydwac albo filmiki albo zdjecia
#mozna je przsetawiac (swapowac)
#gdy sie renderuje filmik to zmienia sie plik jak zmienia sie beat
#mozliwe czasy filmików: taki jak dlugosc danej muzyki
#przejscia - w zlaeznosci od muzyki okreslone przescia 
# te ktore sie najlepiej z nia komponuja
# renderuje sie filmik,
#mozna pobrac wyrenderowany filmik, 
# uwaga ma byc w wymiarach tik tokowych na telefony
#infomacja dl auzytkonika - brak pobrania to strata






# Directory for uploaded files
UPLOAD_DIR = "uploads"
os.makedirs(UPLOAD_DIR, exist_ok=True)

# Function to generate TikTok video
def generate_tiktok(image_paths, audio_path, output_path="tiktok.mp4"):
    try:
        # Load audio and detect beats
        y, sr = librosa.load(audio_path, sr=None)
        tempo, beats = librosa.beat.beat_track(y=y, sr=sr)
        beat_times = librosa.frames_to_time(beats, sr=sr)

        # Create video clips for each beat
        clips = []
        n_images = len(image_paths)
        for i, beat_time in enumerate(beat_times):
            img = image_paths[i % n_images]
            if i < len(beat_times) - 1:
                duration = beat_times[i + 1] - beat_time
            else:
                duration = 1.0  # Default duration for the last clip
            clips.append(ImageClip(img).set_duration(duration))

        # Combine clips and add audio
        video = concatenate_videoclips(clips, method="compose")
        audio = AudioFileClip(audio_path)
        video = video.set_audio(audio)
        video.write_videofile(output_path, fps=24, codec="libx264")
        return output_path
    except Exception as e:
        raise Exception(f"Error generating video: {str(e)}")

# Serve the main page
@app.route("/")
def index():
    return render_template("index.html")

# Handle file uploads and video generation
@app.route("/generate", methods=["POST"])
def generate():
    try:
        # Get uploaded files
        images = request.files.getlist("images")
        music = request.files["music"]

        if not images or not music:
            return {"error": "Please upload at least one image and one audio file"}, 400

        # Save uploaded files
        image_paths = []
        for img in images:
            path = os.path.join(UPLOAD_DIR, img.filename)
            img.save(path)
            image_paths.append(path)

        music_path = os.path.join(UPLOAD_DIR, music.filename)
        music.save(music_path)

        # Generate video
        output_path = os.path.join(UPLOAD_DIR, "tiktok.mp4")
        generate_tiktok(image_paths, music_path, output_path)

        # Return the generated video
        return send_file(output_path, mimetype="video/mp4")
    except Exception as e:
        return {"error": str(e)}, 500

if __name__ == "__main__":
    app.run(debug=True)