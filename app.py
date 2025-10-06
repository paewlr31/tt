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

app = Flask(__name__)

UPLOAD_FOLDER = os.path.join(os.path.dirname(__file__), "music")
MY_MUSIC_FOLDER = os.path.join(os.path.dirname(__file__), "myMusic")
VIDEO_FOLDER = os.path.join(os.path.dirname(__file__), "videos")
THUMBNAIL_FOLDER = os.path.join(os.path.dirname(__file__), "static/thumbnails")
RESIZED_VIDEOS_FOLDER = os.path.join(os.path.dirname(__file__), "resizedVideos")
TT_FINAL_VIDEO_FOLDER = os.path.join(os.path.dirname(__file__), "ttFinalVideo")
os.makedirs(RESIZED_VIDEOS_FOLDER, exist_ok=True)
os.makedirs(TT_FINAL_VIDEO_FOLDER, exist_ok=True)
os.makedirs(UPLOAD_FOLDER, exist_ok=True)
os.makedirs(MY_MUSIC_FOLDER, exist_ok=True)
os.makedirs(VIDEO_FOLDER, exist_ok=True)
os.makedirs(THUMBNAIL_FOLDER, exist_ok=True)

# Przechowujemy proces renderowania
render_process = None

def terminate_ffmpeg_processes():
    """Zamyka wszystkie procesy FFmpeg działające w systemie."""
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
    """Normalizuje nazwę pliku i dodaje unikalny znacznik, jeśli plik istnieje."""
    name, ext = os.path.splitext(filename)
    safe_name = re.sub(r'[^a-zA-Z0-9]', '_', name).strip('_')
    base_name = safe_name
    counter = 1
    folder = VIDEO_FOLDER if ext.lower() in ['.mp4', '.avi', '.webm', '.mov'] else UPLOAD_FOLDER
    save_path = os.path.join(folder, safe_name + ext.lower())
    while os.path.exists(save_path):
        safe_name = f"{base_name}_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{counter}"
        save_path = os.path.join(folder, safe_name + ext.lower())
        counter += 1
    return safe_name + ext.lower()

def sanitize_slajtMusic_files():
    """Zastępuje spacje i znaki specjalne w nazwach plików w folderze slajtMusic."""
    music_dir = os.path.join(os.getcwd(), "slajtMusic")
    if not os.path.exists(music_dir):
        print(f"Folder {music_dir} nie istnieje!")
        return
    
    for filename in os.listdir(music_dir):
        if filename.lower().endswith((".mp3", ".wav", ".ogg")):
            # Zamień spacje i znaki specjalne na podkreślniki
            safe_name = re.sub(r'[^a-zA-Z0-9.]', '_', filename).strip('_')
            # Usuń wielokrotne podkreślniki
            safe_name = re.sub(r'_+', '_', safe_name)
            if safe_name != filename:
                old_path = os.path.join(music_dir, filename)
                new_path = os.path.join(music_dir, safe_name)
                try:
                    os.rename(old_path, new_path)
                    print(f"Zmieniono nazwę pliku: {filename} -> {safe_name}")
                except Exception as e:
                    print(f"Błąd przy zmianie nazwy pliku {filename}: {str(e)}")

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
    music_path = os.path.join(UPLOAD_FOLDER, safe_filename)
    my_music_path = os.path.join(MY_MUSIC_FOLDER, safe_filename)

    try:
        for f in os.listdir(UPLOAD_FOLDER):
            os.remove(os.path.join(UPLOAD_FOLDER, f))
            print(f"Usunięto poprzedni plik z music/: {f}")
    except Exception as e:
        print(f"Błąd przy czyszczeniu folderu music/: {e}")

    try:
        # Zapisz plik tymczasowo, aby odczytać długość
        with tempfile.NamedTemporaryFile(delete=False, suffix=os.path.splitext(safe_filename)[1]) as temp_file:
            file.save(temp_file.name)
            duration = get_audio_duration(temp_file.name)
        
        # Zapisz plik w docelowych lokalizacjach
        file.stream.seek(0)
        file.save(music_path)
        print(f"Zapisano plik do music/: {music_path}")
        file.stream.seek(0)
        file.save(my_music_path)
        print(f"Zapisano kopię pliku do myMusic/: {my_music_path}")
        
        return jsonify({
            "path": f"/music/{safe_filename}",
            "original_name": file.filename,
            "my_music_path": f"/myMusic/{safe_filename}",
            "duration": duration  # Dodajemy długość do odpowiedzi
        })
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
    thumbnail_filename = f"{safe_filename}.jpg"
    thumbnail_path = os.path.join(THUMBNAIL_FOLDER, thumbnail_filename)
    try:
        file.save(save_path)
        print(f"Zapisano plik wideo: {save_path}")
        thumbnail_success = generate_thumbnail(save_path, thumbnail_path)
        thumbnail_url = f"/static/thumbnails/{thumbnail_filename}" if thumbnail_success and os.path.exists(thumbnail_path) else "/static/placeholder.jpg"
        print(f"Thumbnail URL: {thumbnail_url} dla pliku {safe_filename}")
        return jsonify({"path": f"/videos/{safe_filename}", "thumbnail": thumbnail_url, "original_name": file.filename})
    except Exception as e:
        print(f"Błąd zapisu pliku wideo: {str(e)}")
        return jsonify({"error": f"Błąd zapisu pliku: {str(e)}"}), 500

@app.route("/remove_thumbnail", methods=["POST"])
def remove_thumbnail():
    data = request.get_json()
    if not data or "filename" not in data:
        return jsonify({"error": "Brak nazwy pliku miniaturki"}), 400
    
    filename = data["filename"]
    video_filename = data.get("video_filename")
    thumbnail_path = os.path.join(THUMBNAIL_FOLDER, filename)
    failed_files = []

    if video_filename:
        video_path = os.path.join(VIDEO_FOLDER, video_filename)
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

@app.route("/static/thumbnails/<path:filename>")
def serve_thumbnail(filename):
    try:
        print(f"Żądanie miniaturki: {filename}")
        return send_from_directory(THUMBNAIL_FOLDER, filename)
    except Exception as e:
        print(f"Błąd serwowania miniaturki {filename}: {str(e)}")
        return jsonify({"error": f"Nie znaleziono miniaturki: {filename}"}), 404

@app.route("/render", methods=["GET"])
def render_tiktok():
    global render_process
    # Pobierz parametry z żądania
    text = request.args.get("text", "")
    font = request.args.get("font", "Impact")
    font_size = request.args.get("fontSize", "60")
    font_color = request.args.get("fontColor", "#FFFFFF")
    stroke_color = request.args.get("strokeColor", "black")
    stroke_width = request.args.get("strokeWidth", "2")

    # Walidacja obecności plików
    video_files = [f for f in os.listdir(VIDEO_FOLDER) if f.lower().endswith((".mp4", ".avi", ".webm", ".mov"))]
    audio_files = [f for f in os.listdir(UPLOAD_FOLDER) if f.lower().endswith((".mp3", ".wav", ".ogg"))]
    if not video_files:
        return Response("data: [ERROR] Brak filmów w folderze videos\n\n", mimetype="text/event-stream")
    if not audio_files:
        return Response("data: [ERROR] Brak muzyki w folderze music\n\n", mimetype="text/event-stream")

    def generate_logs():
        global render_process
        try:
            # Uruchom test.py z parametrami
            cmd = [
                "python", "test.py",
                "--text", text,
                "--font", font,
                "--font-size", font_size,
                "--font-color", font_color,
                "--stroke-color", stroke_color,
                "--stroke-width", stroke_width
            ]
            print(f"Uruchamiam test.py z komendą: {' '.join(cmd)}")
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
            print(f"Błąd podczas renderowania: {str(e)}")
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

@app.route("/download", methods=["GET"])
def download_result():
    files = glob.glob(os.path.join(TT_FINAL_VIDEO_FOLDER, "*.mp4"))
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

            for attempt in range(5):
                try:
                    if os.path.exists(latest_file):
                        os.remove(latest_file)
                        print(f"Usunięto plik po pobraniu: {latest_file}")
                    break
                except PermissionError as e:
                    print(f"Próba {attempt + 1}/5: Błąd usuwania pliku {latest_file}: {str(e)}")
                    time.sleep(1)
                except Exception as e:
                    print(f"Próba {attempt + 1}/5: Inny błąd przy usuwaniu pliku {latest_file}: {str(e)}")
                    break

            folders_to_clear = [
                UPLOAD_FOLDER,
                RESIZED_VIDEOS_FOLDER,
                THUMBNAIL_FOLDER,
                TT_FINAL_VIDEO_FOLDER,
                VIDEO_FOLDER
            ]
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
                                except Exception as e:
                                    print(f"Próba {attempt + 1}/5: Inny błąd przy usuwaniu pliku {file_path}: {str(e)}")
                                    break
        except Exception as e:
            print(f"Błąd ogólny podczas czyszczenia po pobraniu: {str(e)}")
        
        return response

    return send_file(temp_file, as_attachment=True, download_name="TikTok_Final.mp4")

@app.route("/clear", methods=["POST"])
def clear():
    folders_to_clear = [
        UPLOAD_FOLDER,
        RESIZED_VIDEOS_FOLDER,
        THUMBNAIL_FOLDER,
        TT_FINAL_VIDEO_FOLDER,
        VIDEO_FOLDER
    ]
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
            else:
                print(f"Folder {folder} nie istnieje, pomijam czyszczenie")

        if failed_files:
            return jsonify({
                "error": "Nie udało się usunąć niektórych plików",
                "failed_files": failed_files
            }), 500
        return jsonify({"message": "Foldery music, resizedVideos, thumbnails, ttFinalVideo i videos wyczyszczone!"})

    except Exception as e:
        print(f"Błąd podczas czyszczenia: {str(e)}")
        return jsonify({"error": f"Błąd podczas czyszczenia: {str(e)}"}), 500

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
    try:
        files = [f for f in os.listdir(MY_MUSIC_FOLDER) if f.lower().endswith((".mp3", ".wav", ".ogg"))]
        file_data = [
            {"filename": f, "duration": get_audio_duration(os.path.join(MY_MUSIC_FOLDER, f))}
            for f in files
        ]
        print(f"Lista utworów z myMusic/: {file_data}")
        return jsonify(file_data)
    except Exception as e:
        print(f"Błąd ładowania listy myMusic/: {str(e)}")
        return jsonify({"error": f"Błąd ładowania listy myMusic/: {str(e)}"}), 500

@app.route("/add_to_music", methods=["POST"])
def add_to_music():
    data = request.get_json()
    if not data or "filename" not in data or "source_path" not in data:
        return jsonify({"error": "Brak wymaganych danych: filename i source_path"}), 400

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
        for f in os.listdir(UPLOAD_FOLDER):
            file_path = os.path.join(UPLOAD_FOLDER, f)
            if os.path.isfile(file_path):
                os.remove(file_path)
                print(f"Usunięto poprzedni plik z music/: {f}")
    except Exception as e:
        print(f"Błąd przy czyszczeniu folderu music/: {e}")
        return jsonify({"error": f"Błąd przy czyszczeniu folderu music: {str(e)}"}), 500

    destination_path = os.path.join(UPLOAD_FOLDER, filename)
    try:
        shutil.copy2(source_file, destination_path)
        print(f"Skopiowano plik do music/: {destination_path}")
        return jsonify({"message": f"Plik {filename} dodano do folderu music", "path": f"/music/{filename}"})
    except Exception as e:
        print(f"Błąd kopiowania pliku {filename}: {str(e)}")
        return jsonify({"error": f"Błąd kopiowania pliku: {str(e)}"}), 500

@app.route("/remove_from_music", methods=["POST"])
def remove_from_music():
    data = request.get_json()
    if not data or "filename" not in data:
        return jsonify({"error": "Brak nazwy pliku"}), 400

    filename = data["filename"]
    file_path = os.path.join(UPLOAD_FOLDER, filename)

    if not os.path.exists(file_path):
        return jsonify({"message": f"Plik {filename} nie istnieje w folderze music"}), 200

    try:
        os.remove(file_path)
        print(f"Usunięto plik z music/: {file_path}")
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
    file_path = os.path.join(MY_MUSIC_FOLDER, filename)

    if not os.path.exists(file_path):
        return jsonify({"message": f"Plik {filename} nie istnieje w folderze myMusic"}), 200

    try:
        os.remove(file_path)
        print(f"Usunięto plik z myMusic/: {file_path}")
        return jsonify({"message": f"Plik {filename} usunięto z folderu myMusic"})
    except Exception as e:
        print(f"Błąd przy usuwaniu pliku {filename} z folderu myMusic: {str(e)}")
        return jsonify({"error": f"Błąd przy usuwaniu pliku: {str(e)}"}), 500

if __name__ == "__main__":
    sanitize_slajtMusic_files()
    app.run(debug=True)