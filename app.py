import os
import re
import ffmpeg
from datetime import datetime
import subprocess
import glob
import shutil
import time
import tempfile
import psutil
import signal
from flask import Flask, after_this_request, render_template, request, jsonify, send_from_directory, Response, send_file
import uuid

app = Flask(__name__)

# Główny folder uploads
UPLOADS_BASE_FOLDER = os.path.join(os.path.dirname(__file__), "uploads")
os.makedirs(UPLOADS_BASE_FOLDER, exist_ok=True)

# Przechowujemy proces renderowania
render_process = None

def terminate_ffmpeg_processes():
    """Zamyka wszystkie procesy FFmpeg działające w systemie."""
    try:
        for proc in psutil.process_iter(['name', 'cmdline']):
            if proc.info['name'].lower() in ['ffmpeg', 'ffmpeg.exe'] and proc.is_running():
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

def sanitize_filename(filename, directory):
    """Normalizuje nazwę pliku i dodaje unikalny znacznik, jeśli plik istnieje."""
    name, ext = os.path.splitext(filename)
    safe_name = re.sub(r'[^a-zA-Z0-9]', '_', name).strip('_')
    safe_name = re.sub(r'_+', '_', safe_name)
    new_filename = safe_name + ext.lower()
    counter = 1
    base_name = safe_name
    while os.path.exists(os.path.join(directory, new_filename)):
        new_filename = f"{base_name}_{counter}{ext.lower()}"
        counter += 1
    return new_filename

def is_filename_sanitized(filename):
    """Sprawdza, czy nazwa pliku jest już bezpieczna (zawiera tylko dozwolone znaki)."""
    name, ext = os.path.splitext(filename)
    safe_name = re.sub(r'[^a-zA-Z0-9]', '_', name).strip('_')
    safe_name = re.sub(r'_+', '_', safe_name)
    return filename == safe_name + ext.lower()

def sanitize_slajtMusic_files():
    """Zastępuje spacje i znaki specjalne w nazwach plików w folderze slajtMusic."""
    music_dir = os.path.join(os.getcwd(), "slajtMusic")
    if not os.path.exists(music_dir):
        print(f"Folder {music_dir} nie istnieje!")
        return
    
    for filename in os.listdir(music_dir):
        if filename.lower().endswith((".mp3", ".wav", ".ogg")):
            if is_filename_sanitized(filename):
                print(f"Pomijam plik {filename} - nazwa jest już bezpieczna")
                continue
            safe_name = sanitize_filename(filename, music_dir)
            if safe_name != filename:
                old_path = os.path.join(music_dir, filename)
                new_path = os.path.join(music_dir, safe_name)
                try:
                    os.rename(old_path, new_path)
                    print(f"Zmieniono nazwę pliku: {filename} -> {safe_name}")
                except Exception as e:
                    print(f"Błąd przy zmianie nazwy pliku {filename}: {str(e)}")
            else:
                print(f"Pomijam plik {filename} - nazwa nie wymaga zmiany")

def generate_thumbnail(video_path, thumbnail_path):
    """Generuje miniaturkę dla pliku wideo przy użyciu FFmpeg."""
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

def get_audio_duration(file_path):
    """Zwraca długość pliku audio w sekundach przy użyciu FFmpeg."""
    try:
        probe = ffmpeg.probe(file_path)
        duration = float(probe['format']['duration'])
        print(f"Odczytano długość dla {file_path}: {duration}s")
        return duration
    except ffmpeg.Error as e:
        print(f"Błąd FFmpeg przy odczycie długości dla {file_path}: {e.stderr.decode()}")
        return 0
    except Exception as e:
        print(f"Inny błąd przy odczycie długości dla {file_path}: {str(e)}")
        return 0

def create_tiktok_folders(tiktok_id):
    """Tworzy strukturę folderów dla danego TikToka."""
    tiktok_folder = os.path.join(UPLOADS_BASE_FOLDER, tiktok_id)
    folders = {
        'music': os.path.join(tiktok_folder, "music"),
        'resizedVideos': os.path.join(tiktok_folder, "resizedVideos"),
        'thumbnails': os.path.join(tiktok_folder, "static/thumbnails"),
        'videos': os.path.join(tiktok_folder, "videos"),
        'ttFinalVideo': os.path.join(tiktok_folder, "ttFinalVideo"),
    }
    for folder in folders.values():
        os.makedirs(folder, exist_ok=True)
    return folders

@app.route("/")
def index():
    return render_template("index.html")

@app.route("/upload/<tiktok_id>", methods=["POST"])
def upload(tiktok_id):
    if "file" not in request.files:
        return jsonify({"error": "Brak pliku"}), 400
    file = request.files["file"]
    if file.filename == "":
        return jsonify({"error": "Nie wybrano pliku"}), 400
    if not file.mimetype.startswith("audio/"):
        return jsonify({"error": "Plik musi być audio (mp3, wav, ogg)"}), 400

    folders = create_tiktok_folders(tiktok_id)
    safe_filename = sanitize_filename(file.filename, folders['music'])
    music_path = os.path.join(folders['music'], safe_filename)
    my_music_path = os.path.join(os.path.dirname(__file__), "myMusic", safe_filename)

    try:
        for f in os.listdir(folders['music']):
            os.remove(os.path.join(folders['music'], f))
            print(f"Usunięto poprzedni plik z {folders['music']}: {f}")
    except Exception as e:
        print(f"Błąd przy czyszczeniu folderu {folders['music']}: {e}")

    try:
        with tempfile.NamedTemporaryFile(delete=False, suffix=os.path.splitext(safe_filename)[1]) as temp_file:
            file.save(temp_file.name)
            duration = get_audio_duration(temp_file.name)
        
        file.stream.seek(0)
        file.save(music_path)
        print(f"Zapisano plik do {music_path}")
        file.stream.seek(0)
        file.save(my_music_path)
        print(f"Zapisano kopię pliku do myMusic/: {my_music_path}")
        
        return jsonify({
            "path": f"/uploads/{tiktok_id}/music/{safe_filename}",
            "original_name": file.filename,
            "my_music_path": f"/myMusic/{safe_filename}",
            "duration": duration
        })
    except Exception as e:
        print(f"Błąd zapisu pliku audio: {str(e)}")
        return jsonify({"error": f"Błąd zapisu pliku: {str(e)}"}), 500

@app.route("/upload_video/<tiktok_id>", methods=["POST"])
def upload_video(tiktok_id):
    if "file" not in request.files:
        return jsonify({"error": "Brak pliku"}), 400
    file = request.files["file"]
    if file.filename == "":
        return jsonify({"error": "Nie wybrano pliku"}), 400
    if not file.mimetype in ["video/mp4", "video/avi", "video/webm", "video/quicktime"]:
        return jsonify({"error": "Plik musi być wideo (mp4, avi, webm, mov)"}), 400
    
    folders = create_tiktok_folders(tiktok_id)
    safe_filename = sanitize_filename(file.filename, folders['videos'])
    save_path = os.path.join(folders['videos'], safe_filename)
    thumbnail_filename = f"{os.path.splitext(safe_filename)[0]}.jpg"
    thumbnail_path = os.path.join(folders['thumbnails'], thumbnail_filename)
    
    try:
        file.save(save_path)
        print(f"Zapisano plik wideo: {save_path}")
        thumbnail_success = generate_thumbnail(save_path, thumbnail_path)
        thumbnail_url = f"/uploads/{tiktok_id}/static/thumbnails/{thumbnail_filename}" if thumbnail_success and os.path.exists(thumbnail_path) else "/static/placeholder.jpg"
        print(f"Thumbnail URL: {thumbnail_url} dla pliku {safe_filename}")
        return jsonify({"path": f"/uploads/{tiktok_id}/videos/{safe_filename}", "thumbnail": thumbnail_url, "original_name": file.filename})
    except Exception as e:
        print(f"Błąd zapisu pliku wideo: {str(e)}")
        return jsonify({"error": f"Błąd zapisu pliku: {str(e)}"}), 500

@app.route("/remove_thumbnail/<tiktok_id>", methods=["POST"])
def remove_thumbnail(tiktok_id):
    data = request.get_json()
    if not data or "filename" not in data:
        return jsonify({"error": "Brak nazwy pliku miniaturki"}), 400
    
    folders = create_tiktok_folders(tiktok_id)
    filename = data["filename"]
    video_filename = data.get("video_filename")
    thumbnail_path = os.path.join(folders['thumbnails'], filename)
    failed_files = []

    if video_filename:
        video_path = os.path.join(folders['videos'], video_filename)
        if os.path.exists(video_path):
            for attempt in range(5):
                try:
                    terminate_ffmpeg_processes()
                    os.unlink(video_path)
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

@app.route("/playlist/<tiktok_id>")
def playlist(tiktok_id):
    folders = create_tiktok_folders(tiktok_id)
    try:
        files = [f for f in os.listdir(folders['music']) if f.lower().endswith((".mp3", ".wav", ".ogg"))]
        print(f"Playlist audio dla TikToka {tiktok_id}: {files}")
        return jsonify(files)
    except Exception as e:
        print(f"Błąd ładowania playlisty audio dla TikToka {tiktok_id}: {str(e)}")
        return jsonify({"error": f"Błąd ładowania playlisty: {str(e)}"}), 500

@app.route("/video_playlist/<tiktok_id>")
def video_playlist(tiktok_id):
    folders = create_tiktok_folders(tiktok_id)
    try:
        files = [f for f in os.listdir(folders['videos']) if f.lower().endswith((".mp4", ".avi", ".webm", ".mov"))]
        print(f"Playlist wideo dla TikToka {tiktok_id}: {files}")
        return jsonify(files)
    except Exception as e:
        print(f"Błąd ładowania playlisty wideo dla TikToka {tiktok_id}: {str(e)}")
        return jsonify({"error": f"Błąd ładowania playlisty: {str(e)}"}), 500

@app.route("/uploads/<tiktok_id>/music/<path:filename>")
def serve_music(tiktok_id, filename):
    folders = create_tiktok_folders(tiktok_id)
    try:
        print(f"Żądanie pliku audio dla TikToka {tiktok_id}: {filename}")
        return send_from_directory(folders['music'], filename)
    except Exception as e:
        print(f"Błąd serwowania pliku audio {filename} dla TikToka {tiktok_id}: {str(e)}")
        return jsonify({"error": f"Nie znaleziono pliku: {filename}"}), 404

@app.route("/uploads/<tiktok_id>/videos/<path:filename>")
def serve_video(tiktok_id, filename):
    folders = create_tiktok_folders(tiktok_id)
    try:
        print(f"Żądanie pliku wideo dla TikToka {tiktok_id}: {filename}")
        return send_from_directory(folders['videos'], filename)
    except Exception as e:
        print(f"Błąd serwowania pliku wideo {filename} dla TikToka {tiktok_id}: {str(e)}")
        return jsonify({"error": f"Nie znaleziono pliku: {filename}"}), 404

@app.route("/uploads/<tiktok_id>/static/thumbnails/<path:filename>")
def serve_thumbnail(tiktok_id, filename):
    folders = create_tiktok_folders(tiktok_id)
    try:
        print(f"Żądanie miniaturki dla TikToka {tiktok_id}: {filename}")
        return send_from_directory(folders['thumbnails'], filename)
    except Exception as e:
        print(f"Błąd serwowania miniaturki {filename} dla TikToka {tiktok_id}: {str(e)}")
        return jsonify({"error": f"Nie znaleziono miniaturki: {filename}"}), 404

@app.route("/render/<tiktok_id>", methods=["GET"])
def render_tiktok(tiktok_id):
    global render_process
    folders = create_tiktok_folders(tiktok_id)
    text = request.args.get("text", "")
    font = request.args.get("font", "Impact")
    font_size = request.args.get("fontSize", "60")
    font_color = request.args.get("fontColor", "#FFFFFF")
    stroke_color = request.args.get("strokeColor", "black")
    stroke_width = request.args.get("strokeWidth", "2")
    beats_per_change = request.args.get("beatsPerChange", "1")

    video_files = [f for f in os.listdir(folders['videos']) if f.lower().endswith((".mp4", ".avi", ".webm", ".mov"))]
    audio_files = [f for f in os.listdir(folders['music']) if f.lower().endswith((".mp3", ".wav", ".ogg"))]
    if not video_files:
        return Response(f"data: [ERROR] Brak filmów w folderze {folders['videos']}\n\n", mimetype="text/event-stream")
    if not audio_files:
        return Response(f"data: [ERROR] Brak muzyki w folderze {folders['music']}\n\n", mimetype="text/event-stream")

    def generate_logs():
        global render_process
        try:
            cmd = [
                "python", "test.py",
                "--tiktok_id", tiktok_id,
                "--text", text,
                "--font", font,
                "--font-size", font_size,
                "--font-color", font_color,
                "--stroke-color", stroke_color,
                "--stroke-width", stroke_width,
                "--beats-per-change", beats_per_change
            ]
            print(f"Uruchamiam test.py dla TikToka {tiktok_id} z komendą: {' '.join(cmd)}")
            render_process = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                universal_newlines=True,
                creationflags=subprocess.CREATE_NEW_PROCESS_GROUP
            )
            print(f"Rozpoczęto proces renderowania o PID: {render_process.pid}")
            for line in render_process.stdout:
                yield f"data: {line.strip()}\n\n"
            render_process.wait()
            if render_process.returncode == 0:
                yield "data: ✅ Rendering zakończony!\n\n"
            else:
                yield f"data: [ERROR] Renderowanie zakończone z błędem, kod: {render_process.returncode}\n\n"
        except Exception as e:
            print(f"Błąd podczas renderowania dla TikToka {tiktok_id}: {str(e)}")
            yield f"data: Błąd renderowania: {str(e)}\n\n"
        finally:
            terminate_ffmpeg_processes()
            render_process = None

    return Response(generate_logs(), mimetype="text/event-stream")

@app.route("/cancel_render", methods=["POST"])
def cancel_render():
    global render_process
    try:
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
                terminate_ffmpeg_processes()
                render_process = None
                return jsonify({"message": "Generowanie TikToka anulowano"})
        else:
            print("Brak aktywnego procesu renderowania")
            terminate_ffmpeg_processes()
            return jsonify({"message": "Brak aktywnego procesu renderowania"}), 200
    except Exception as e:
        print(f"Błąd ogólny przy anulowaniu: {str(e)}")
        terminate_ffmpeg_processes()
        return jsonify({"error": f"Błąd ogólny: {str(e)}"}), 500

@app.route("/download/<tiktok_id>", methods=["GET"])
def download_result(tiktok_id):
    folders = create_tiktok_folders(tiktok_id)
    files = glob.glob(os.path.join(folders['ttFinalVideo'], "*.mp4"))
    if not files:
        return jsonify({"error": "Brak wygenerowanego pliku"}), 404
    
    latest_file = max(files, key=os.path.getctime)
    temp_dir = tempfile.gettempdir()
    temp_file = os.path.join(temp_dir, f"TikTok_Final_{os.path.basename(latest_file)}")
    shutil.copy2(latest_file, temp_file)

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

            tiktok_folder = os.path.join(UPLOADS_BASE_FOLDER, tiktok_id)
            if os.path.exists(tiktok_folder):
                shutil.rmtree(tiktok_folder)
                print(f"Usunięto folder TikToka: {tiktok_folder}")

        except Exception as e:
            print(f"Błąd ogólny podczas czyszczenia po pobraniu: {str(e)}")
        
        return response

    return send_file(temp_file, as_attachment=True, download_name="TikTok_Final.mp4")

@app.route("/clear/<tiktok_id>", methods=["POST"])
def clear(tiktok_id):
    """Usuwa całą zawartość folderu uploads, bez wyjątków."""
    try:
        # Zakończ wszystkie procesy FFmpeg przed usuwaniem
        terminate_ffmpeg_processes()

        # Ścieżka do folderu uploads
        uploads_folder = os.path.join(os.path.dirname(__file__), "uploads")

        if not os.path.exists(uploads_folder):
            print(f"Folder {uploads_folder} nie istnieje, pomijam czyszczenie")
            return jsonify({"message": "Folder uploads nie istnieje, brak elementów do usunięcia"}), 200

        # Iteruj po wszystkich elementach w folderze uploads
        failed_files = []
        for item in os.listdir(uploads_folder):
            item_path = os.path.join(uploads_folder, item)
            for attempt in range(5):
                try:
                    if os.path.isfile(item_path):
                        os.remove(item_path)
                        print(f"Usunięto plik: {item_path}")
                    elif os.path.isdir(item_path):
                        shutil.rmtree(item_path)
                        print(f"Usunięto folder: {item_path}")
                    break
                except PermissionError as e:
                    print(f"Próba {attempt + 1}/5: Błąd usuwania {item_path}: {str(e)}")
                    time.sleep(1)  # Poczekaj przed kolejną próbą
                    if attempt == 4:
                        terminate_ffmpeg_processes()  # Ponowna próba zamknięcia procesów
                        try:
                            if os.path.isfile(item_path):
                                os.remove(item_path)
                                print(f"Usunięto plik po ponownym zamknięciu FFmpeg: {item_path}")
                            elif os.path.isdir(item_path):
                                shutil.rmtree(item_path)
                                print(f"Usunięto folder po ponownym zamknięciu FFmpeg: {item_path}")
                        except Exception as e:
                            print(f"Ostateczny błąd usuwania {item_path}: {str(e)}")
                            failed_files.append(item_path)
                except Exception as e:
                    print(f"Próba {attempt + 1}/5: Inny błąd przy usuwaniu {item_path}: {str(e)}")
                    failed_files.append(item_path)
                    break

        if failed_files:
            return jsonify({
                "error": "Nie udało się usunąć niektórych elementów",
                "failed_files": failed_files
            }), 500

        return jsonify({"message": "Cała zawartość folderu uploads została usunięta!"}), 200

    except Exception as e:
        print(f"Błąd ogólny podczas czyszczenia folderu uploads: {str(e)}")
        return jsonify({"error": f"Błąd ogólny: {str(e)}"}), 500

@app.route("/slajtMusic/<path:filename>")
def serve_slajt_music(filename):
    music_dir = os.path.join(os.getcwd(), "slajtMusic")
    print(f"Żądanie pliku audio (slajtMusic): {filename}")
    return send_from_directory(music_dir, filename)

@app.route("/slajtMusic")
def get_slajt_music_list():
    music_dir = os.path.join(os.getcwd(), "slajtMusic")
    try:
        files = [f for f in os.listdir(music_dir) if f.lower().endswith((".mp3", ".wav", ".ogg"))]
        file_data = [
            {"filename": f, "duration": get_audio_duration(os.path.join(music_dir, f))}
            for f in files
        ]
        print(f"Lista utworów z slajtMusic: {file_data}")
        return jsonify(file_data)
    except Exception as e:
        print(f"Błąd ładowania listy slajtMusic: {str(e)}")
        return jsonify({"error": f"Błąd ładowania listy slajtMusic: {str(e)}"}), 500

@app.route("/myMusic/<path:filename>")
def serve_my_music(filename):
    music_dir = os.path.join(os.getcwd(), "myMusic")
    print(f"Żądanie pliku audio (myMusic): {filename}")
    return send_from_directory(music_dir, filename)

@app.route("/myMusic")
def get_my_music_list():
    music_dir = os.path.join(os.getcwd(), "myMusic")
    try:
        files = [f for f in os.listdir(music_dir) if f.lower().endswith((".mp3", ".wav", ".ogg"))]
        file_data = [
            {"filename": f, "duration": get_audio_duration(os.path.join(music_dir, f))}
            for f in files
        ]
        print(f"Lista utworów z myMusic/: {file_data}")
        return jsonify(file_data)
    except Exception as e:
        print(f"Błąd ładowania listy myMusic/: {str(e)}")
        return jsonify({"error": f"Błąd ładowania listy myMusic/: {str(e)}"}), 500

@app.route("/add_to_music/<tiktok_id>", methods=["POST"])
def add_to_music(tiktok_id):
    data = request.get_json()
    if not data or "filename" not in data or "source_path" not in data:
        return jsonify({"error": "Brak wymaganych danych: filename i source_path"}), 400

    folders = create_tiktok_folders(tiktok_id)
    filename = data["filename"]
    source_path = data["source_path"]

    if source_path.startswith("/slajtMusic/"):
        source_dir = os.path.join(os.getcwd(), "slajtMusic")
    elif source_path.startswith("/myMusic/"):
        source_dir = os.path.join(os.getcwd(), "myMusic")
    else:
        return jsonify({"error": "Nieprawidłowa ścieżka źródłowa"}), 400

    source_file = os.path.join(source_dir, filename)
    if not os.path.exists(source_file):
        return jsonify({"error": f"Plik {filename} nie istnieje w folderze źródłowym"}), 404

    try:
        for f in os.listdir(folders['music']):
            file_path = os.path.join(folders['music'], f)
            if os.path.isfile(file_path):
                os.remove(file_path)
                print(f"Usunięto poprzedni plik z {folders['music']}: {f}")
    except Exception as e:
        print(f"Błąd przy czyszczeniu folderu {folders['music']}: {e}")
        return jsonify({"error": f"Błąd przy czyszczeniu folderu music: {str(e)}"}), 500

    destination_path = os.path.join(folders['music'], filename)
    try:
        shutil.copy2(source_file, destination_path)
        print(f"Skopiowano plik do {folders['music']}: {destination_path}")
        return jsonify({"message": f"Plik {filename} dodano do folderu music", "path": f"/uploads/{tiktok_id}/music/{filename}"})
    except Exception as e:
        print(f"Błąd kopiowania pliku {filename}: {str(e)}")
        return jsonify({"error": f"Błąd kopiowania pliku: {str(e)}"}), 500

@app.route("/remove_from_music/<tiktok_id>", methods=["POST"])
def remove_from_music(tiktok_id):
    data = request.get_json()
    if not data or "filename" not in data:
        return jsonify({"error": "Brak nazwy pliku"}), 400

    folders = create_tiktok_folders(tiktok_id)
    filename = data["filename"]
    file_path = os.path.join(folders['music'], filename)

    if not os.path.exists(file_path):
        return jsonify({"message": f"Plik {filename} nie istnieje w folderze music"}), 200

    try:
        os.remove(file_path)
        print(f"Usunięto plik z {folders['music']}: {file_path}")
        return jsonify({"message": f"Plik {filename} usunięto z folderu music"})
    except Exception as e:
        print(f"Błąd przy usuwaniu pliku {filename} z folderu music: {str(e)}")
        return jsonify({"error": f"Błąd przy usuwaniu pliku: {str(e)}"}), 500

@app.route("/remove_from_my_music", methods=["POST"])
def remove_from_my_music():
    data = request.get_json()
    if not data or "filename" not in data:
        return jsonify({"error": "Brak nazwy pliku"}), 400

    filename = data["filename"]
    file_path = os.path.join(os.path.dirname(__file__), "myMusic", filename)

    if not os.path.exists(file_path):
        return jsonify({"message": f"Plik {filename} nie istnieje w folderze myMusic"}), 200

    try:
        os.remove(file_path)
        print(f"Usunięto plik z myMusic/: {file_path}")
        return jsonify({"message": f"Plik {filename} usunięto z folderu myMusic"})
    except Exception as e:
        print(f"Błąd przy usuwaniu pliku {filename} z folderu myMusic: {str(e)}")
        return jsonify({"error": f"Błąd przy usuwaniu pliku: {str(e)}"}), 500

@app.route("/create_tiktok", methods=["POST"])
def create_tiktok():
    tiktok_id = str(uuid.uuid4())
    create_tiktok_folders(tiktok_id)
    return jsonify({"tiktok_id": tiktok_id})

if __name__ == "__main__":
    sanitize_slajtMusic_files()
    app.run(debug=True)