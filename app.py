import os
import re
import ffmpeg
import uuid
import zipfile
from datetime import datetime
import subprocess
import glob
import shutil
import time
import tempfile
import psutil
import signal
from flask import Flask, after_this_request, render_template, request, jsonify, send_from_directory, Response, send_file
from queue import Queue
from threading import Thread, Lock
from pathlib import Path
import json

app = Flask(__name__)

# Globalna kolejka renderowania i mutex
render_queue = Queue()
queue_lock = Lock()
current_task_id = None
render_process = None

# Ścieżki do folderów nadrzędnych
BASE_DIR = os.path.dirname(__file__)
UPLOAD_FOLDER = os.path.join(BASE_DIR, "uploads")
MY_MUSIC_FOLDER = os.path.join(BASE_DIR, "myMusic")
SLAJT_MUSIC_FOLDER = os.path.join(BASE_DIR, "slajtMusic")
os.makedirs(UPLOAD_FOLDER, exist_ok=True)
os.makedirs(MY_MUSIC_FOLDER, exist_ok=True)
os.makedirs(SLAJT_MUSIC_FOLDER, exist_ok=True)

# Lista przechowująca informacje o zadaniach
tasks = {}  # {task_id: {"status": "...", "videos": [], "audio": "", "text": "", "font": "", "font_size": "", "output_file": "", "folders": {...}}}

def terminate_ffmpeg_processes():
    """Zamyka wszystkie procesy FFmpeg."""
    try:
        for proc in psutil.process_iter(['name', 'cmdline']):
            if proc.info['name'].lower() in ['ffmpeg.exe', 'ffmpeg'] and proc.is_running():
                try:
                    proc.terminate()
                    proc.wait(timeout=3)
                    print(f"Zakończono proces FFmpeg: PID {proc.pid}, cmdline: {' '.join(proc.info['cmdline'])}")
                except psutil.TimeoutExpired:
                    proc.kill()
                    print(f"Siłowe zakończenie FFmpeg: PID {proc.pid}")
                except Exception as e:
                    print(f"Błąd przy zamykaniu FFmpeg PID {proc.pid}: {str(e)}")
    except Exception as e:
        print(f"Błąd ogólny przy zamykaniu procesów FFmpeg: {str(e)}")

def sanitize_filename(filename):
    """Normalizuje nazwę pliku z unikalnym znacznikiem."""
    name, ext = os.path.splitext(filename)
    safe_name = re.sub(r'[^a-zA-Z0-9]', '_', name).strip('_')
    return f"{safe_name}_{uuid.uuid4().hex[:8]}{ext.lower()}"

def create_task_folders(task_id):
    """Tworzy foldery dla konkretnego zadania TikToka."""
    task_dir = os.path.join(UPLOAD_FOLDER, f"tiktok_{task_id}")
    folders = {
        "videos": os.path.join(task_dir, "videos"),
        "music": os.path.join(task_dir, "music"),
        "thumbnails": os.path.join(task_dir, "thumbnails"),
        "resized_videos": os.path.join(task_dir, "resizedVideos"),
        "final_video": os.path.join(task_dir, "ttFinalVideo")
    }
    for folder in folders.values():
        os.makedirs(folder, exist_ok=True)
    return folders

def generate_thumbnail(video_path, thumbnail_path):
    """Generuje miniaturkę dla pliku wideo."""
    try:
        stream = ffmpeg.input(video_path, ss=0)
        stream = ffmpeg.output(stream, thumbnail_path, vframes=1, format='image2', loglevel='error')
        ffmpeg.run(stream)
        print(f"Wygenerowano miniaturkę: {thumbnail_path}")
        return True
    except ffmpeg.Error as e:
        print(f"Błąd FFmpeg przy generowaniu miniaturki dla {video_path}: {e.stderr.decode()}")
        return False
    except Exception as e:
        print(f"Inny błąd przy generowaniu miniaturki dla {video_path}: {str(e)}")
        return False
    finally:
        terminate_ffmpeg_processes()

@app.route("/")
def index():
    return render_template("index.html")

@app.route("/create_task", methods=["POST"])
def create_task():
    """Tworzy nowe zadanie TikToka."""
    task_id = uuid.uuid4().hex
    tasks[task_id] = {
        "status": "created",
        "videos": [],
        "audio": "",
        "text": "",
        "font": "Arial",
        "font_size": "48",
        "font_color": "#FFFF00",
        "output_file": "",
        "folders": create_task_folders(task_id)
    }
    return jsonify({"task_id": task_id})

@app.route("/upload/<task_id>", methods=["POST"])
def upload(task_id):
    """Wgrywa plik audio dla konkretnego zadania."""
    if task_id not in tasks:
        return jsonify({"error": "Nieprawidłowe ID zadania"}), 400
    if "file" not in request.files:
        return jsonify({"error": "Brak pliku"}), 400
    file = request.files["file"]
    if file.filename == "":
        return jsonify({"error": "Nie wybrano pliku"}), 400
    if not file.mimetype.startswith("audio/"):
        return jsonify({"error": "Plik musi być audio (mp3, wav, ogg)"}), 400

    safe_filename = sanitize_filename(file.filename)
    music_path = os.path.join(tasks[task_id]["folders"]["music"], safe_filename)
    my_music_path = os.path.join(MY_MUSIC_FOLDER, safe_filename)

    try:
        for f in os.listdir(tasks[task_id]["folders"]["music"]):
            os.remove(os.path.join(tasks[task_id]["folders"]["music"], f))
            print(f"Usunięto poprzedni plik z music/{task_id}: {f}")
    except Exception as e:
        print(f"Błąd przy czyszczeniu folderu music/{task_id}: {e}")

    try:
        file.stream.seek(0)
        file.save(music_path)
        file.stream.seek(0)
        file.save(my_music_path)
        tasks[task_id]["audio"] = safe_filename
        print(f"Zapisano plik audio dla zadania {task_id}: {music_path}")
        return jsonify({
            "path": f"/music/{task_id}/{safe_filename}",
            "original_name": file.filename,
            "my_music_path": f"/myMusic/{safe_filename}"
        })
    except Exception as e:
        print(f"Błąd zapisu pliku audio: {str(e)}")
        return jsonify({"error": f"Błąd zapisu pliku: {str(e)}"}), 500

@app.route("/upload_video/<task_id>", methods=["POST"])
def upload_video(task_id):
    """Wgrywa plik wideo dla konkretnego zadania."""
    if task_id not in tasks:
        return jsonify({"error": "Nieprawidłowe ID zadania"}), 400
    if "file" not in request.files:
        return jsonify({"error": "Brak pliku"}), 400
    file = request.files["file"]
    if file.filename == "":
        return jsonify({"error": "Nie wybrano pliku"}), 400
    if not file.mimetype in ["video/mp4", "video/avi", "video/webm", "video/quicktime"]:
        return jsonify({"error": "Plik musi być wideo (mp4, avi, webm, mov)"}), 400

    safe_filename = sanitize_filename(file.filename)
    save_path = os.path.join(tasks[task_id]["folders"]["videos"], safe_filename)
    thumbnail_filename = f"{safe_filename}.jpg"
    thumbnail_path = os.path.join(tasks[task_id]["folders"]["thumbnails"], thumbnail_filename)
    try:
        file.save(save_path)
        tasks[task_id]["videos"].append(safe_filename)
        thumbnail_success = generate_thumbnail(save_path, thumbnail_path)
        thumbnail_url = f"/static/thumbnails/{task_id}/{thumbnail_filename}" if thumbnail_success else "/static/placeholder.jpg"
        print(f"Zapisano wideo dla zadania {task_id}: {save_path}")
        return jsonify({"path": f"/videos/{task_id}/{safe_filename}", "thumbnail": thumbnail_url, "original_name": file.filename})
    except Exception as e:
        print(f"Błąd zapisu pliku wideo: {str(e)}")
        return jsonify({"error": f"Błąd zapisu pliku: {str(e)}"}), 500

@app.route("/remove_thumbnail/<task_id>", methods=["POST"])
def remove_thumbnail(task_id):
    """Usuwa miniaturkę i powiązany plik wideo dla zadania."""
    if task_id not in tasks:
        return jsonify({"error": "Nieprawidłowe ID zadania"}), 400
    data = request.get_json()
    if not data or "filename" not in data:
        return jsonify({"error": "Brak nazwy pliku miniaturki"}), 400

    filename = data["filename"]
    video_filename = data.get("video_filename")
    thumbnail_path = os.path.join(tasks[task_id]["folders"]["thumbnails"], filename)
    failed_files = []

    if video_filename:
        video_path = os.path.join(tasks[task_id]["folders"]["videos"], video_filename)
        if os.path.exists(video_path):
            for attempt in range(5):
                try:
                    os.unlink(video_path)
                    if video_filename in tasks[task_id]["videos"]:
                        tasks[task_id]["videos"].remove(video_filename)
                    print(f"Usunięto plik wideo: {video_path}")
                    break
                except PermissionError as e:
                    print(f"Próba {attempt + 1}/5: Błąd usuwania pliku {video_path}: {str(e)}")
                    time.sleep(1)
                except Exception as e:
                    print(f"Próba {attempt + 1}/5: Inny błąd przy usuwaniu pliku {video_path}: {str(e)}")
                    failed_files.append(video_path)
                    break

    if os.path.exists(thumbnail_path):
        for attempt in range(5):
            try:
                os.unlink(thumbnail_path)
                print(f"Usunięto miniaturkę: {thumbnail_path}")
                break
            except PermissionError as e:
                print(f"Próba {attempt + 1}/5: Błąd usuwania pliku {thumbnail_path}: {str(e)}")
                time.sleep(1)
            except Exception as e:
                print(f"Próba {attempt + 1}/5: Inny błąd przy usuwaniu pliku {thumbnail_path}: {str(e)}")
                failed_files.append(thumbnail_path)
                break

    if failed_files:
        return jsonify({"error": "Nie udało się usunąć niektórych plików", "failed_files": failed_files}), 500
    return jsonify({"message": f"Usunięto pliki: {filename}" + (f" i {video_filename}" if video_filename else "")}), 200

@app.route("/playlist/<task_id>")
def playlist(task_id):
    """Zwraca playlistę audio dla zadania."""
    if task_id not in tasks:
        return jsonify({"error": "Nieprawidłowe ID zadania"}), 400
    try:
        files = [f for f in os.listdir(tasks[task_id]["folders"]["music"]) if f.lower().endswith((".mp3", ".wav", ".ogg"))]
        print(f"Playlist audio dla zadania {task_id}: {files}")
        return jsonify(files)
    except Exception as e:
        print(f"Błąd ładowania playlisty audio: {str(e)}")
        return jsonify({"error": f"Błąd ładowania playlisty: {str(e)}"}), 500

@app.route("/video_playlist/<task_id>")
def video_playlist(task_id):
    """Zwraca playlistę wideo dla zadania."""
    if task_id not in tasks:
        return jsonify({"error": "Nieprawidłowe ID zadania"}), 400
    try:
        files = [f for f in os.listdir(tasks[task_id]["folders"]["videos"]) if f.lower().endswith((".mp4", ".avi", ".webm", ".mov"))]
        print(f"Playlist wideo dla zadania {task_id}: {files}")
        return jsonify(files)
    except Exception as e:
        print(f"Błąd ładowania playlisty wideo: {str(e)}")
        return jsonify({"error": f"Błąd ładowania playlisty: {str(e)}"}), 500

@app.route("/music/<task_id>/<path:filename>")
def serve_music(task_id, filename):
    """Serwuje plik audio dla zadania."""
    if task_id not in tasks:
        return jsonify({"error": "Nieprawidłowe ID zadania"}), 400
    try:
        print(f"Żądanie pliku audio: {filename} dla zadania {task_id}")
        return send_from_directory(tasks[task_id]["folders"]["music"], filename)
    except Exception as e:
        print(f"Błąd serwowania pliku audio {filename}: {str(e)}")
        return jsonify({"error": f"Nie znaleziono pliku: {filename}"}), 404

@app.route("/videos/<task_id>/<path:filename>")
def serve_video(task_id, filename):
    """Serwuje plik wideo dla zadania."""
    if task_id not in tasks:
        return jsonify({"error": "Nieprawidłowe ID zadania"}), 400
    try:
        print(f"Żądanie pliku wideo: {filename} dla zadania {task_id}")
        return send_from_directory(tasks[task_id]["folders"]["videos"], filename)
    except Exception as e:
        print(f"Błąd serwowania pliku wideo {filename}: {str(e)}")
        return jsonify({"error": f"Nie znaleziono pliku: {filename}"}), 404

@app.route("/static/thumbnails/<task_id>/<path:filename>")
def serve_thumbnail(task_id, filename):
    """Serwuje miniaturkę dla zadania."""
    if task_id not in tasks:
        return jsonify({"error": "Nieprawidłowe ID zadania"}), 400
    try:
        print(f"Żądanie miniaturki: {filename} dla zadania {task_id}")
        return send_from_directory(tasks[task_id]["folders"]["thumbnails"], filename)
    except Exception as e:
        print(f"Błąd serwowania miniaturki {filename}: {str(e)}")
        return jsonify({"error": f"Nie znaleziono miniaturki: {filename}"}), 404

@app.route("/slajtMusic/<path:filename>")
def serve_slajt_music(filename):
    """Serwuje plik audio z folderu slajtMusic."""
    try:
        print(f"Żądanie pliku audio (slajtMusic): {filename}")
        return send_from_directory(SLAJT_MUSIC_FOLDER, filename)
    except Exception as e:
        print(f"Błąd serwowania pliku audio {filename}: {str(e)}")
        return jsonify({"error": f"Nie znaleziono pliku: {filename}"}), 404

@app.route("/slajtMusic")
def get_slajt_music_list():
    """Zwraca listę utworów z folderu slajtMusic."""
    try:
        files = [f for f in os.listdir(SLAJT_MUSIC_FOLDER) if f.lower().endswith((".mp3", ".wav", ".ogg"))]
        print(f"Lista utworów z slajtMusic: {files}")
        return jsonify(files)
    except Exception as e:
        print(f"Błąd ładowania listy slajtMusic: {str(e)}")
        return jsonify({"error": f"Błąd ładowania listy slajtMusic: {str(e)}"}), 500

@app.route("/myMusic/<path:filename>")
def serve_my_music(filename):
    """Serwuje plik audio z folderu myMusic."""
    try:
        print(f"Żądanie pliku audio (myMusic): {filename}")
        return send_from_directory(MY_MUSIC_FOLDER, filename)
    except Exception as e:
        print(f"Błąd serwowania pliku audio {filename}: {str(e)}")
        return jsonify({"error": f"Nie znaleziono pliku: {filename}"}), 404

@app.route("/myMusic")
def get_my_music_list():
    """Zwraca listę utworów z folderu myMusic."""
    try:
        files = [f for f in os.listdir(MY_MUSIC_FOLDER) if f.lower().endswith((".mp3", ".wav", ".ogg"))]
        print(f"Lista utworów z myMusic: {files}")
        return jsonify(files)
    except Exception as e:
        print(f"Błąd ładowania listy myMusic: {str(e)}")
        return jsonify({"error": f"Błąd ładowania listy myMusic: {str(e)}"}), 500

@app.route("/add_to_music/<task_id>", methods=["POST"])
def add_to_music(task_id):
    """Dodaje plik audio do folderu music zadania."""
    if task_id not in tasks:
        return jsonify({"error": "Nieprawidłowe ID zadania"}), 400
    data = request.get_json()
    if not data or "filename" not in data or "source_path" not in data:
        return jsonify({"error": "Brak wymaganych danych: filename i source_path"}), 400

    filename = data["filename"]
    source_path = data["source_path"]

    if source_path.startswith("/slajtMusic/"):
        source_dir = SLAJT_MUSIC_FOLDER
    elif source_path.startswith("/myMusic/"):
        source_dir = MY_MUSIC_FOLDER
    else:
        return jsonify({"error": "Nieprawidłowa ścieżka źródłowa"}), 400

    source_file = os.path.join(source_dir, filename)
    if not os.path.exists(source_file):
        return jsonify({"error": f"Plik {filename} nie istnieje w folderze źródłowym"}), 404

    try:
        for f in os.listdir(tasks[task_id]["folders"]["music"]):
            file_path = os.path.join(tasks[task_id]["folders"]["music"], f)
            if os.path.isfile(file_path):
                os.remove(file_path)
                print(f"Usunięto poprzedni plik z music/{task_id}: {f}")
    except Exception as e:
        print(f"Błąd przy czyszczeniu folderu music/{task_id}: {e}")
        return jsonify({"error": f"Błąd przy czyszczeniu folderu music: {str(e)}"}), 500

    destination_path = os.path.join(tasks[task_id]["folders"]["music"], filename)
    try:
        shutil.copy2(source_file, destination_path)
        tasks[task_id]["audio"] = filename
        print(f"Skopiowano plik do music/{task_id}: {destination_path}")
        return jsonify({"message": f"Plik {filename} dodano do folderu music", "path": f"/music/{task_id}/{filename}"})
    except Exception as e:
        print(f"Błąd kopiowania pliku {filename}: {str(e)}")
        return jsonify({"error": f"Błąd kopiowania pliku: {str(e)}"}), 500

@app.route("/remove_from_music/<task_id>", methods=["POST"])
def remove_from_music(task_id):
    """Usuwa plik audio z folderu music zadania."""
    if task_id not in tasks:
        return jsonify({"error": "Nieprawidłowe ID zadania"}), 400
    data = request.get_json()
    if not data or "filename" not in data:
        return jsonify({"error": "Brak nazwy pliku"}), 400

    filename = data["filename"]
    file_path = os.path.join(tasks[task_id]["folders"]["music"], filename)

    if not os.path.exists(file_path):
        return jsonify({"message": f"Plik {filename} nie istnieje w folderze music"}), 200

    try:
        os.remove(file_path)
        tasks[task_id]["audio"] = ""
        print(f"Usunięto plik z music/{task_id}: {file_path}")
        return jsonify({"message": f"Plik {filename} usunięto z folderu music"})
    except Exception as e:
        print(f"Błąd przy usuwaniu pliku {filename} z folderu music: {str(e)}")
        return jsonify({"error": f"Błąd przy usuwaniu pliku: {str(e)}"}), 500

@app.route("/remove_from_my_music", methods=["POST"])
def remove_from_my_music():
    """Usuwa plik audio z folderu myMusic."""
    data = request.get_json()
    if not data or "filename" not in data:
        return jsonify({"error": "Brak nazwy pliku"}), 400

    filename = data["filename"]
    file_path = os.path.join(MY_MUSIC_FOLDER, filename)

    if not os.path.exists(file_path):
        return jsonify({"message": f"Plik {filename} nie istnieje w folderze myMusic"}), 200

    try:
        os.remove(file_path)
        print(f"Usunięto plik z myMusic: {file_path}")
        return jsonify({"message": f"Plik {filename} usunięto z folderu myMusic"})
    except Exception as e:
        print(f"Błąd przy usuwaniu pliku {filename} z folderu myMusic: {str(e)}")
        return jsonify({"error": f"Błąd przy usuwaniu pliku: {str(e)}"}), 500

def process_queue():
    """Przetwarza zadania w kolejce."""
    global current_task_id, render_process
    while True:
        with queue_lock:
            if render_queue.empty():
                current_task_id = None
                break
            task_id = render_queue.get()
            current_task_id = task_id
            tasks[task_id]["status"] = "rendering"

        print(f"Rozpoczynam renderowanie zadania {task_id}")
        try:
            cmd = [
                "python", "test.py",
                "--task_id", task_id,
                "--text", tasks[task_id]["text"],
                "--font", tasks[task_id]["font"],
                "--font_size", tasks[task_id]["font_size"],
                "--font_color", tasks[task_id]["font_color"]
            ]
            print(f"Uruchamiam polecenie: {' '.join(cmd)}")
            render_process = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                universal_newlines=True,
                creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if os.name == 'nt' else 0
            )
            for line in render_process.stdout:
                print(f"Log z test.py: {line.strip()}")
                yield f"data: {json.dumps({'task_id': task_id, 'log': line.strip()})}\n\n"
            render_process.wait()
            if render_process.returncode == 0:
                tasks[task_id]["status"] = "completed"
                output_files = glob.glob(os.path.join(tasks[task_id]["folders"]["final_video"], "*.mp4"))
                if output_files:
                    tasks[task_id]["output_file"] = max(output_files, key=os.path.getctime)
                    print(f"Zapisano plik wynikowy: {tasks[task_id]['output_file']}")
                yield f"data: {json.dumps({'task_id': task_id, 'log': '✅ Rendering zakończony!', 'status': 'completed'})}\n\n"
            else:
                tasks[task_id]["status"] = "failed"
                error_msg = f'[ERROR] Renderowanie zakończone z błędem, kod: {render_process.returncode}'
                print(error_msg)
                yield f"data: {json.dumps({'task_id': task_id, 'log': error_msg, 'status': 'failed'})}\n\n"
        except Exception as e:
            tasks[task_id]["status"] = "failed"
            error_msg = f'Błąd renderowania: {str(e)}'
            print(error_msg)
            yield f"data: {json.dumps({'task_id': task_id, 'log': error_msg, 'status': 'failed'})}\n\n"
        finally:
            terminate_ffmpeg_processes()
            render_process = None
            current_task_id = None
            render_queue.task_done()

@app.route("/render", methods=["POST"])
def render_tiktok():
    """Dodaje zadanie renderowania do kolejki."""
    data = request.get_json()
    if not data or "task_id" not in data:
        return jsonify({"error": "Brak task_id w danych"}), 400

    task_id = data["task_id"]
    if task_id not in tasks:
        return jsonify({"error": "Nieprawidłowe ID zadania"}), 400

    tasks[task_id]["text"] = data.get("text", "")
    tasks[task_id]["font"] = data.get("font", "Arial")
    tasks[task_id]["font_size"] = data.get("fontSize", "48")
    tasks[task_id]["font_color"] = data.get("fontColor", "#FFFF00")
    tasks[task_id]["status"] = "queued"

    # Walidacja obecności plików
    video_files = tasks[task_id]["videos"]
    audio_file = tasks[task_id]["audio"]
    print(f"Walidacja zadania {task_id}: filmy={video_files}, audio={audio_file}")
    if not video_files:
        return Response(f"data: {json.dumps({'task_id': task_id, 'log': '[ERROR] Brak filmów w folderze videos', 'status': 'failed'})}\n\n", mimetype="text/event-stream")
    if not audio_file:
        return Response(f"data: {json.dumps({'task_id': task_id, 'log': '[ERROR] Brak muzyki w folderze music', 'status': 'failed'})}\n\n", mimetype="text/event-stream")

    def generate_logs():
        with queue_lock:
            render_queue.put(task_id)
            print(f"Dodano zadanie {task_id} do kolejki renderowania")
            if current_task_id is None:
                for log in process_queue():
                    yield log

    return Response(generate_logs(), mimetype="text/event-stream")

@app.route("/cancel_render/<task_id>", methods=["POST"])
def cancel_render(task_id):
    """Anuluje renderowanie konkretnego zadania."""
    global render_process, current_task_id
    if task_id not in tasks:
        return jsonify({"error": "Nieprawidłowe ID zadania"}), 400

    if current_task_id == task_id and render_process and psutil.pid_exists(render_process.pid):
        try:
            os.kill(render_process.pid, signal.CTRL_BREAK_EVENT)
            render_process.terminate()
            render_process.wait(timeout=3)
            print(f"Zakończono proces renderowania o PID: {render_process.pid}")
            tasks[task_id]["status"] = "canceled"
            yield f"data: {json.dumps({'task_id': task_id, 'log': 'Generowanie anulowano', 'status': 'canceled'})}\n\n"
        except Exception as e:
            print(f"Błąd przy anulowaniu procesu {render_process.pid}: {str(e)}")
            try:
                psutil.Process(render_process.pid).kill()
                print(f"Siłowe zakończenie procesu {render_process.pid}")
            except Exception as e:
                print(f"Błąd przy siłowym zakończeniu procesu {render_process.pid}: {str(e)}")
            tasks[task_id]["status"] = "canceled"
            yield f"data: {json.dumps({'task_id': task_id, 'log': f'Błąd anulowania: {str(e)}', 'status': 'canceled'})}\n\n"
        finally:
            terminate_ffmpeg_processes()
            render_process = None
            current_task_id = None
            return jsonify({"message": f"Generowanie zadania {task_id} anulowano"})
    else:
        tasks[task_id]["status"] = "canceled"
        yield f"data: {json.dumps({'task_id': task_id, 'log': 'Generowanie anulowano', 'status': 'canceled'})}\n\n"
        return jsonify({"message": f"Zadanie {task_id} anulowano lub nie jest aktywne"}), 200

@app.route("/download/<task_id>", methods=["GET"])
def download_result(task_id):
    """Pobiera pojedynczy TikTok i usuwa powiązane pliki."""
    if task_id not in tasks or not tasks[task_id]["output_file"]:
        return jsonify({"error": "Brak wygenerowanego pliku lub nieprawidłowe ID zadania"}), 404

    output_file = tasks[task_id]["output_file"]
    temp_dir = tempfile.gettempdir()
    temp_file = os.path.join(temp_dir, f"TikTok_{task_id}_{os.path.basename(output_file)}")
    shutil.copy2(output_file, temp_file)

    @after_this_request
    def cleanup(response):
        try:
            terminate_ffmpeg_processes()
            for attempt in range(5):
                try:
                    if os.path.exists(temp_file):
                        os.remove(temp_file)
                        print(f"Usunięto tymczasowy plik: {temp_file}")
                    break
                except PermissionError as e:
                    print(f"Próba {attempt + 1}/5: Błąd usuwania pliku {temp_file}: {str(e)}")
                    time.sleep(1)
                except Exception as e:
                    print(f"Próba {attempt + 1}/5: Inny błąd przy usuwaniu pliku {temp_file}: {str(e)}")
                    break

            # Usuń tylko foldery związane z tym zadaniem
            shutil.rmtree(os.path.join(UPLOAD_FOLDER, f"tiktok_{task_id}"), ignore_errors=True)
            print(f"Usunięto foldery zadania {task_id}")
            tasks.pop(task_id, None)
        except Exception as e:
            print(f"Błąd podczas czyszczenia po pobraniu zadania {task_id}: {str(e)}")
        return response

    return send_file(temp_file, as_attachment=True, download_name=f"TikTok_{task_id}.mp4")

@app.route("/download_all", methods=["GET"])
def download_all():
    """Pobiera wszystkie TikToki jako archiwum ZIP i czyści wszystkie foldery."""
    completed_tasks = {tid: task for tid, task in tasks.items() if task["status"] == "completed" and task["output_file"]}
    if not completed_tasks:
        return jsonify({"error": "Brak wygenerowanych TikToków"}), 404

    temp_dir = tempfile.gettempdir()
    zip_path = os.path.join(temp_dir, f"TikToks_{datetime.now().strftime('%Y%m%d_%H%M%S')}.zip")
    with zipfile.ZipFile(zip_path, 'w', zipfile.ZIP_DEFLATED) as zipf:
        for task_id, task in completed_tasks.items():
            output_file = task["output_file"]
            if os.path.exists(output_file):
                zipf.write(output_file, f"TikTok_{task_id}.mp4")

    @after_this_request
    def cleanup(response):
        try:
            terminate_ffmpeg_processes()
            for attempt in range(5):
                try:
                    if os.path.exists(zip_path):
                        os.remove(zip_path)
                        print(f"Usunięto tymczasowe archiwum: {zip_path}")
                    break
                except PermissionError as e:
                    print(f"Próba {attempt + 1}/5: Błąd usuwania pliku {zip_path}: {str(e)}")
                    time.sleep(1)
                except Exception as e:
                    print(f"Próba {attempt + 1}/5: Inny błąd przy usuwaniu pliku {zip_path}: {str(e)}")
                    break

            # Usuń wszystkie foldery i zadania
            shutil.rmtree(UPLOAD_FOLDER, ignore_errors=True)
            tasks.clear()
            os.makedirs(UPLOAD_FOLDER, exist_ok=True)
            print("Wyczyszczono wszystkie foldery i zadania")
        except Exception as e:
            print(f"Błąd podczas czyszczenia po pobraniu wszystkich TikToków: {str(e)}")
        return response

    return send_file(zip_path, as_attachment=True, download_name="All_TikToks.zip")

@app.route("/task_status", methods=["GET"])
def task_status():
    """Zwraca status wszystkich zadań."""
    return jsonify({tid: {"status": task["status"], "output_file": task["output_file"]} for tid, task in tasks.items()})

@app.route("/events")
def events():
    """Strumień zdarzeń dla aktualizacji statusu."""
    def generate():
        while True:
            with queue_lock:
                for task_id in tasks:
                    yield f"data: {json.dumps({'task_id': task_id, 'status': tasks[task_id]['status']})}\n\n"
            time.sleep(1)
    return Response(generate(), mimetype="text/event-stream")

@app.route("/clear", methods=["POST"])
def clear():
    """Czyści wszystkie foldery i zadania."""
    global render_process, current_task_id
    if render_process and psutil.pid_exists(render_process.pid):
        try:
            os.kill(render_process.pid, signal.CTRL_BREAK_EVENT)
            render_process.terminate()
            render_process.wait(timeout=3)
            print(f"Zakończono proces renderowania o PID: {render_process.pid}")
        except Exception as e:
            print(f"Błąd przy anulowaniu procesu {render_process.pid}: {str(e)}")
            try:
                psutil.Process(render_process.pid).kill()
                print(f"Siłowe zakończenie procesu {render_process.pid}")
            except Exception as e:
                print(f"Błąd przy siłowym zakończeniu procesu {render_process.pid}: {str(e)}")
        finally:
            render_process = None
            current_task_id = None

    folders_to_clear = [UPLOAD_FOLDER]
    failed_files = []

    try:
        terminate_ffmpeg_processes()
        for folder in folders_to_clear:
            if os.path.exists(folder):
                for file in os.listdir(folder):
                    file_path = os.path.join(folder, file)
                    if os.path.isfile(file_path):
                        for attempt in range(5):
                            try:
                                os.unlink(file_path)
                                print(f"Usunięto plik z {folder}: {file_path}")
                                break
                            except PermissionError as e:
                                print(f"Próba {attempt + 1}/5: Błąd usuwania pliku {file_path}: {str(e)}")
                                time.sleep(1)
                                if attempt == 4:
                                    terminate_ffmpeg_processes()
                                    try:
                                        os.unlink(file_path)
                                        print(f"Usunięto plik z {folder} po zamknięciu FFmpeg: {file_path}")
                                    except Exception as e:
                                        print(f"Ostateczny błąd usuwania pliku {file_path}: {str(e)}")
                                        failed_files.append(file_path)
                            except Exception as e:
                                print(f"Próba {attempt + 1}/5: Inny błąd przy usuwaniu pliku {file_path}: {str(e)}")
                                failed_files.append(file_path)
                                break
                    elif os.path.isdir(file_path):
                        shutil.rmtree(file_path, ignore_errors=True)
                        print(f"Usunięto folder: {file_path}")
            else:
                print(f"Folder {folder} nie istnieje, pomijam czyszczenie")

        tasks.clear()
        os.makedirs(UPLOAD_FOLDER, exist_ok=True)

        if failed_files:
            return jsonify({"error": "Nie udało się usunąć niektórych plików", "failed_files": failed_files}), 500
        return jsonify({"message": "Wszystkie foldery i zadania wyczyszczone!"})

    except Exception as e:
        print(f"Błąd podczas czyszczenia: {str(e)}")
        return jsonify({"error": f"Błąd podczas czyszczenia: {str(e)}"}), 500
@app.route('/remove_task/<task_id>', methods=['POST'])
def remove_task(task_id):
    folder_path = os.path.join(UPLOAD_FOLDER, f'tiktok_{task_id}')
    try:
        if os.path.exists(folder_path):
            shutil.rmtree(folder_path)  # Usuwa folder i jego zawartość
            return jsonify({"message": f"Usunięto folder tiktok_{task_id}"}), 200
        else:
            return jsonify({"error": f"Folder tiktok_{task_id} nie istnieje"}), 404
    except Exception as e:
        return jsonify({"error": str(e)}), 500
if __name__ == "__main__":
    app.run(debug=True)