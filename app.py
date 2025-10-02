import os
import re
from flask import Flask, render_template, request, jsonify, send_from_directory

app = Flask(__name__)

UPLOAD_FOLDER = os.path.join(os.path.dirname(__file__), "music")
VIDEO_FOLDER = os.path.join(os.path.dirname(__file__), "videos")
os.makedirs(UPLOAD_FOLDER, exist_ok=True)
os.makedirs(VIDEO_FOLDER, exist_ok=True)

def sanitize_filename(filename):
    """Normalizuje nazwę pliku, usuwając spacje i znaki specjalne."""
    name, ext = os.path.splitext(filename)
    safe_name = re.sub(r'[^a-zA-Z0-9]', '_', name).strip('_')
    return safe_name + ext.lower()

@app.route("/")
def index():
    return render_template("index.html")

@app.route("/upload", methods=["POST"])
def upload():
    if "file" not in request.files:
        return jsonify({"error": "Brak pliku"}), 400
    file = request.files["file"]
    if file.filename == "":
        return jsonify({"error": "Nie wybrano pliku"}), 400
    if not file.mimetype.startswith("audio/"):
        return jsonify({"error": "Plik musi być audio (mp3, wav, ogg)"}), 400
    
    safe_filename = sanitize_filename(file.filename)
    save_path = os.path.join(UPLOAD_FOLDER, safe_filename)
    try:
        file.save(save_path)
        print(f"Zapisano plik audio: {save_path}")
        return jsonify({"path": f"/music/{safe_filename}"})
    except Exception as e:
        print(f"Błąd zapisu pliku audio: {str(e)}")
        return jsonify({"error": f"Błąd zapisu pliku: {str(e)}"}), 500

@app.route("/upload_video", methods=["POST"])
def upload_video():
    if "file" not in request.files:
        return jsonify({"error": "Brak pliku"}), 400
    file = request.files["file"]
    if file.filename == "":
        return jsonify({"error": "Nie wybrano pliku"}), 400
    if not file.mimetype in ["video/mp4", "video/avi", "video/webm", "video/quicktime"]:
        return jsonify({"error": "Plik musi być wideo (mp4, avi, webm, mov)"}), 400
    
    safe_filename = sanitize_filename(file.filename)
    save_path = os.path.join(VIDEO_FOLDER, safe_filename)
    try:
        file.save(save_path)
        print(f"Zapisano plik wideo: {save_path}")
        return jsonify({"path": f"/videos/{safe_filename}"})
    except Exception as e:
        print(f"Błąd zapisu pliku wideo: {str(e)}")
        return jsonify({"error": f"Błąd zapisu pliku: {str(e)}"}), 500

@app.route("/playlist")
def playlist():
    try:
        files = [f for f in os.listdir(UPLOAD_FOLDER) if f.lower().endswith((".mp3", ".wav", ".ogg"))]
        print(f"Playlist audio: {files}")
        return jsonify(files)
    except Exception as e:
        print(f"Błąd ładowania playlisty audio: {str(e)}")
        return jsonify({"error": f"Błąd ładowania playlisty: {str(e)}"}), 500

@app.route("/video_playlist")
def video_playlist():
    try:
        files = [f for f in os.listdir(VIDEO_FOLDER) if f.lower().endswith((".mp4", ".avi", ".webm", ".mov"))]
        print(f"Playlist wideo: {files}")
        return jsonify(files)
    except Exception as e:
        print(f"Błąd ładowania playlisty wideo: {str(e)}")
        return jsonify({"error": f"Błąd ładowania playlisty: {str(e)}"}), 500

@app.route("/music/<path:filename>")
def serve_music(filename):
    try:
        print(f"Żądanie pliku audio: {filename}")
        return send_from_directory(UPLOAD_FOLDER, filename)
    except Exception as e:
        print(f"Błąd serwowania pliku audio {filename}: {str(e)}")
        return jsonify({"error": f"Nie znaleziono pliku: {filename}"}), 404

@app.route("/videos/<path:filename>")
def serve_video(filename):
    try:
        print(f"Żądanie pliku wideo: {filename}")
        return send_from_directory(VIDEO_FOLDER, filename)
    except Exception as e:
        print(f"Błąd serwowania pliku wideo {filename}: {str(e)}")
        return jsonify({"error": f"Nie znaleziono pliku: {filename}"}), 404

@app.route("/clear", methods=["POST"])
def clear():
    try:
        for file in os.listdir(UPLOAD_FOLDER):
            file_path = os.path.join(UPLOAD_FOLDER, file)
            if os.path.isfile(file_path):
                os.unlink(file_path)
                print(f"Usunięto plik audio: {file_path}")
        for file in os.listdir(VIDEO_FOLDER):
            file_path = os.path.join(VIDEO_FOLDER, file)
            if os.path.isfile(file_path):
                os.unlink(file_path)
                print(f"Usunięto plik wideo: {file_path}")
        return jsonify({"message": "Foldery music i videos wyczyszczone!"})
    except Exception as e:
        print(f"Błąd podczas czyszczenia: {str(e)}")
        return jsonify({"error": f"Błąd podczas czyszczenia: {str(e)}"}), 500

if __name__ == "__main__":
    app.run(debug=True)