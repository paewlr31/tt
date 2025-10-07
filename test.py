import os
import ffmpeg
import sys
import re
import math
import argparse
import time
from datetime import datetime
import librosa
import numpy as np
from moviepy.editor import VideoFileClip, AudioFileClip, concatenate_videoclips

def get_video_info(input_path):
    """Pobiera informacje o wideo"""
    try:
        probe = ffmpeg.probe(input_path)
        video_stream = next((stream for stream in probe['streams'] if stream['codec_type'] == 'video'), None)
        
        if video_stream:
            width = int(video_stream['width'])
            height = int(video_stream['height'])
            pix_fmt = video_stream.get('pix_fmt', 'yuv420p')
            
            if 'r_frame_rate' in video_stream:
                fps_str = video_stream['r_frame_rate']
                if '/' in fps_str:
                    num, den = fps_str.split('/')
                    fps = float(num) / float(den)
                else:
                    fps = float(fps_str)
            else:
                fps = 60.0
            
            duration = float(probe['format']['duration']) if 'duration' in probe['format'] else None
            return width, height, fps, pix_fmt, duration
        
        return None, None, 60.0, 'yuv420p', None
        
    except Exception as e:
        print(f"Błąd przy odczycie informacji o wideo: {e}")
        return None, None, 60.0, 'yuv420p', None

def get_audio_duration(audio_path):
    """Pobiera długość pliku audio"""
    try:
        probe = ffmpeg.probe(audio_path)
        duration = float(probe['format']['duration'])
        return duration
    except Exception as e:
        print(f"Błąd przy odczycie długości audio: {e}")
        return None

def detect_beats(audio_path):
    """Wykrywa bity w pliku audio za pomocą librosa"""
    try:
        y, sr = librosa.load(audio_path, sr=None)
        tempo, beat_frames = librosa.beat.beat_track(y=y, sr=sr)

        if isinstance(tempo, (np.ndarray, list)):
            tempo = float(tempo[0])

        beat_times = librosa.frames_to_time(beat_frames, sr=sr).tolist()
        print(f"Wykryto tempo: {tempo:.2f} BPM")
        print(f"Znaczniki bitów (sekundy): {beat_times}")
        return beat_times
    except Exception as e:
        print(f"Błąd przy wykrywaniu bitów: {e}")
        return []

def remove_black_bars(input_path, output_path):
    """KROK 1: Usuwa czarne pasy i zapisuje plik pośredni"""
    try:
        print(f"KROK 1: Usuwanie czarnych pasów dla {input_path}...")
        
        probe = ffmpeg.input(input_path, ss=0, t=10)
        cropdetect_output = (
            ffmpeg.output(probe, "null", f='null', vf='cropdetect=24:16:0')
            .overwrite_output()
            .run(capture_stdout=True, capture_stderr=True)
        )

        matches = re.findall(r'crop=(\d+:\d+:\d+:\d+)', cropdetect_output[1].decode('utf-8'))
        if matches:
            crop_filter = matches[-1]
            print(f"Wykryto czarne pasy: {crop_filter}")
            
            (
                ffmpeg.input(input_path)
                .output(
                    output_path, 
                    vf=f"crop={crop_filter}",
                    **{
                        'c:v': 'libx264',
                        'preset': 'fast',
                        'crf': '23',
                        'r': 60,
                        'vsync': 'cfr',
                        'pix_fmt': 'yuv420p',
                        'c:a': 'aac',
                        'b:a': '192k'
                    }
                )
                .overwrite_output()
                .run()
            )
            print(f"Usunięto czarne pasy, zapisano do: {output_path}")
            return True
        else:
            print("Nie wykryto czarnych pasów - kopiuję oryginał")
            ffmpeg.input(input_path).output(output_path, c='copy').run(overwrite_output=True)
            return False
            
    except ffmpeg.Error as e:
        print('Błąd FFmpeg przy usuwaniu pasów:', e.stderr.decode() if e.stderr else str(e))
        return False
    except Exception as e:
        print(f'Inny błąd przy usuwaniu pasów: {e}')
        return False

def calculate_scale_params(input_width, input_height, target_width=1080, target_height=1920):
    """Oblicza parametry skalowania do formatu 1080x1920 (9:16)"""
    target_ratio = target_height / target_width
    input_ratio = input_height / input_width
    
    print(f"Oryginalne: {input_width}x{input_height} (ratio: {input_ratio:.3f})")
    print(f"Docelowe: {target_width}x{target_height} (ratio: {target_ratio:.3f})")
    
    width_ratio = target_width / input_width
    height_ratio = target_height / input_height
    
    print(f"Proporcje skalowania: szerokość={width_ratio:.3f}, wysokość={height_ratio:.3f}")
    
    if width_ratio > 1 and height_ratio > 1:
        scale_factor = min(width_ratio, height_ratio)
        print(f"Oba za małe - powiększamy x{scale_factor:.3f}")
        
    elif width_ratio < 1 and height_ratio < 1:
        scale_factor = min(width_ratio, height_ratio)
        print(f"Oba za duże - zmniejszamy x{scale_factor:.3f}")
        
    else:
        if input_ratio > target_ratio:
            scale_factor = height_ratio
            print(f"Wysokość dominuje - skalowanie x{scale_factor:.3f}")
        else:
            scale_factor = width_ratio
            print(f"Szerokość dominuje - skalowanie x{scale_factor:.3f}")
    
    new_width = int(input_width * scale_factor)
    new_height = int(input_height * scale_factor)
    
    new_width = new_width if new_width % 2 == 0 else new_width - 1
    new_height = new_height if new_height % 2 == 0 else new_height - 1
    
    print(f"Po skalowaniu: {new_width}x{new_height}")
    
    need_padding = (new_width != target_width) or (new_height != target_height)
    
    return new_width, new_height, need_padding

def resize_to_tiktok(input_path, output_path, target_width=1080, target_height=1920):
    """KROK 2: Skalowanie do formatu TikTok 1080x1920 - bez dźwięku"""
    try:
        print(f"KROK 2: Skalowanie do formatu 1080x1920 dla {input_path}...")
        
        width, height, fps, pix_fmt, duration = get_video_info(input_path)
        if width is None:
            print("Błąd: Nie udało się odczytać wymiarów wideo")
            return
            
        print(f"Wideo po usunięciu pasów: {width}x{height} {fps}FPS, format: {pix_fmt}")
        
        scale_width, scale_height, need_padding = calculate_scale_params(width, height, target_width, target_height)
        
        filters = [f"scale={scale_width}:{scale_height}:flags=lanczos"]
        
        if need_padding:
            x_offset = f"({target_width}-iw)/2"
            y_offset = f"({target_height}-ih)/2"
            pad_filter = f"pad={target_width}:{target_height}:{x_offset}:{y_offset}:black"
            filters.append(pad_filter)
            print(f"Dodano czarne pasy do {target_width}x{target_height}")
        
        final_filter = ",".join(filters)
        print(f"Finalny filtr: {final_filter}")
        
        (
            ffmpeg.input(input_path)
            .output(
                output_path, 
                vf=final_filter,
                **{
                    'r': 60,
                    'vsync': 'cfr',
                    'c:v': 'libx264',
                    'preset': 'fast',
                    'crf': '23',
                    'pix_fmt': 'yuv420p',
                    'profile:v': 'high',
                    'an': None,
                    'movflags': '+faststart'
                }
            )
            .overwrite_output()
            .run()
        )
        
        print(f"Gotowe! Zapisano do {output_path} (bez dźwięku)")
        
        final_width, final_height, final_fps, final_pix_fmt, final_duration = get_video_info(output_path)
        if final_width and final_height:
            print(f"Wymiary wynikowe: {final_width}x{final_height} {final_fps}FPS")
            if final_width == target_width and final_height == target_height:
                print("[OK] Sukces: Wymiary docelowe 1080x1920 osiągnięte!")
        
    except ffmpeg.Error as e:
        print('Błąd FFmpeg przy skalowaniu:', e.stderr.decode() if e.stderr else str(e))
        raise
    except Exception as e:
        print(f'Inny błąd przy skalowaniu: {e}')
        raise

def remove_black_bars_and_resize(input_path, final_output_path, temp_file):
    """Główna funkcja: najpierw usuwa pasy, potem skaluje"""
    try:
        print(f"Rozpoczynam KROK 1 dla {input_path}...")
        bars_removed = remove_black_bars(input_path, temp_file)
        
        if bars_removed:
            print("[OK] Czarne pasy usunięte pomyślnie")
        else:
            print("[OK] Brak czarnych pasów do usunięcia")
        
        print(f"Rozpoczynam KROK 2 dla {input_path}...")
        resize_to_tiktok(temp_file, final_output_path)
        
        try:
            if os.path.exists(temp_file):
                os.remove(temp_file)
                print(f"Usunięto plik tymczasowy: {temp_file}")
        except Exception as e:
            print(f"Uwaga: Nie udało się usunąć pliku tymczasowego: {temp_file}")
        
        print(f"[OK] Przetwarzanie zakończone pomyślnie dla {final_output_path}!")
        
    except Exception as e:
        print(f'Błąd: {e}')
        try:
            if os.path.exists(temp_file):
                os.remove(temp_file)
        except:
            pass
        raise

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

def concatenate_videos_with_music(video_folder, audio_folder, output_folder, text="", font="Impact", font_size=60, font_color="#FFFFFF", stroke_color="black", stroke_width=2, beats_per_change=1):
    """Skleja filmy z folderu z muzyką, synchronizując zmiany z bitami, i dodaje tekst"""
    try:
        print(f"Sklejanie filmów z folderu {video_folder} z muzyką z folderu {audio_folder}...")
        
        video_files = [
            f for f in os.listdir(video_folder)
            if os.path.isfile(os.path.join(video_folder, f)) and f.lower().endswith('.mp4')
        ]
        if not video_files:
            print("[ERROR] Nie znaleziono filmów w folderze", video_folder)
            return
        
        audio_extensions = ('.mp3', '.wav')
        audio_files = [
            f for f in os.listdir(audio_folder)
            if os.path.isfile(os.path.join(audio_folder, f)) and f.lower().endswith(audio_extensions)
        ]
        if not audio_files:
            print("[ERROR] Nie znaleziono plików audio w folderze", audio_folder)
            return
        audio_path = os.path.join(audio_folder, audio_files[0])
        print(f"Wybrano plik muzyczny: {audio_path}")
        
        audio_duration = get_audio_duration(audio_path)
        if audio_duration is None:
            print("[ERROR] Nie udało się odczytać długości muzyki")
            return
        print(f"Długość muzyki: {audio_duration:.2f} sekund")
        
        beat_times = detect_beats(audio_path)
        if not beat_times:
            print("[ERROR] Nie wykryto bitów w muzyce, używam domyślnych interwałów")
            beat_times = [float(i) for i in range(0, int(max(1, audio_duration)), 1)]
        if beat_times[-1] < audio_duration:
            beat_times.append(audio_duration)
        
        # Grupowanie bitów według beats_per_change
        grouped_beat_times = []
        for i in range(0, len(beat_times), beats_per_change):
            if i == 0:
                grouped_beat_times.append(beat_times[0])
            else:
                grouped_beat_times.append(beat_times[min(i, len(beat_times)-1)])
        if grouped_beat_times[-1] < audio_duration:
            grouped_beat_times.append(audio_duration)
        print(f"Znaczniki bitów po grupowaniu (co {beats_per_change}): {grouped_beat_times}")
        
        clips = []
        video_paths = [os.path.join(video_folder, f) for f in video_files]
        offsets = {path: 0.0 for path in video_paths}
        n = len(video_paths)
        
        for i in range(len(grouped_beat_times) - 1):
            start = grouped_beat_times[i]
            end = grouped_beat_times[i + 1]
            duration = end - start
            src = video_paths[i % n]
            
            clip = VideoFileClip(src)
            clip = clip.without_audio()
            
            offset = offsets.get(src, 0)
            if offset + duration > clip.duration:
                offset = 0
            sub = clip.subclip(offset, min(offset + duration, clip.duration))
            
            if sub.duration < duration:
                loops = int(np.ceil(duration / sub.duration))
                sub = concatenate_videoclips([sub] * loops).subclip(0, duration)
            else:
                sub = sub.set_duration(duration)
            
            clips.append(sub)
            offsets[src] = offset + duration
            print(f"Dodano segment: {os.path.basename(src)}, start={offset:.2f}s, duration={duration:.2f}s")
        
        final_clip = concatenate_videoclips(clips, method="chain")
        
        video_duration = final_clip.duration
        print(f"Długość finalnego wideo: {video_duration:.2f} sekund")
        if video_duration < audio_duration:
            print(f"[WARNING] Wideo ({video_duration:.2f}s) krótsze niż audio ({audio_duration:.2f}s), dostosowuję audio")
            audio_clip = AudioFileClip(audio_path).subclip(0, video_duration)
        else:
            audio_clip = AudioFileClip(audio_path)
        
        final_clip = final_clip.set_audio(audio_clip)
        
        temp_output = os.path.join(output_folder, "temp_concatenated.mp4")
        final_clip.write_videofile(
            temp_output,
            fps=60,
            codec="libx264",
            audio_codec="aac",
            preset="fast",
            threads=4,
            temp_audiofile="temp-audio.m4a"
        )
        
        try:
            final_clip.close()
            audio_clip.close()
            for c in clips:
                c.close()
        except Exception as e:
            print(f"Błąd przy zamykaniu klipów: {e}")
        
        output_filename = sanitize_filename(f"ttFinalVideo_{datetime.now().strftime('%Y%m%d_%H%M%S')}.mp4", output_folder)
        output_path = os.path.join(output_folder, output_filename)
        if text:
            text_fragments = [f.strip() for f in text.split("/")]
            non_empty_fragments = [f for f in text_fragments if f]
            fragment_count = len(non_empty_fragments) or 1
            fragment_duration = video_duration / fragment_count if fragment_count > 0 else video_duration
            
            drawtext_filters = []
            current_time = 0
            line_spacing = int(font_size * 1.2)
            
            for fragment in text_fragments:
                if not fragment:
                    current_time += fragment_duration
                    continue
                
                word_count = len(fragment.split())
                if word_count > 30:
                    print(f"[WARNING] Fragment '{fragment}' zawiera {word_count} słów, więcej niż limit 30")
                
                lines = split_text_to_lines(fragment, max_words_per_line=3)
                print(f"Podzielono fragment na linie: {lines}")
                
                base_y = int(1920 * 2 / 3)
                for i, line in enumerate(lines):
                    escaped_line = line.replace("'", "''").replace(":", "\\:").replace("%", "\\%").replace(",", "\\,")
                    
                    drawtext = (
                        f"drawtext=text='{escaped_line}':"
                        f"fontfile=/usr/share/fonts/truetype/msttcorefonts/Impact.ttf:"
                        f"fontsize={font_size}:"
                        f"fontcolor={font_color}:"
                        f"borderw={stroke_width}:"
                        f"bordercolor={stroke_color}:"
                        f"x=(w-text_w)/2:"
                        f"y={base_y + i * line_spacing}:"
                        f"enable='between(t,{current_time},{current_time + fragment_duration})'"
                    )
                    drawtext_filters.append(drawtext)
                    print(f"Dodano filtr drawtext dla linii {i+1}: {drawtext}")
                
                current_time += fragment_duration
            
            filter_complex = ",".join(drawtext_filters) if drawtext_filters else "null"
            print(f"Filtry tekstowe: {filter_complex}")
            
            try:
                (
                    ffmpeg.input(temp_output)
                    .output(
                        output_path,
                        vf=filter_complex,
                        **{
                            'c:v': 'libx264',
                            'preset': 'fast',
                            'crf': '23',
                            'r': 60,
                            'pix_fmt': 'yuv420p',
                            'c:a': 'aac',
                            'b:a': '192k',
                            'movflags': '+faststart'
                        }
                    )
                    .overwrite_output()
                    .run()
                )
            except ffmpeg.Error as e:
                print(f"Błąd FFmpeg przy dodawaniu tekstu: {e.stderr.decode() if e.stderr else str(e)}")
                raise
        else:
            (
                ffmpeg.input(temp_output)
                .output(
                    output_path,
                    c='copy',
                    **{
                        'movflags': '+faststart'
                    }
                )
                .overwrite_output()
                .run()
            )
        
        max_attempts = 5
        for attempt in range(1, max_attempts + 1):
            try:
                if os.path.exists(temp_output):
                    os.remove(temp_output)
                    print(f"Usunięto tymczasowy plik: {temp_output}")
                    break
            except Exception as e:
                print(f"Próba {attempt}/{max_attempts}: Błąd usuwania pliku {temp_output}: {e}")
                if attempt < max_attempts:
                    time.sleep(1)
                else:
                    print(f"Nie udało się usunąć pliku tymczasowego: {temp_output}")
        
        print(f"Gotowe! Zapisano sklejoną wersję do {output_path}")
        
        width, height, fps, pix_fmt, duration = get_video_info(output_path)
        if width and height:
            print(f"[OK] Finalne wideo: {width}x{height} {fps}FPS, czas trwania: {duration:.2f}s")
        
    except Exception as e:
        print(f'Inny błąd przy sklejaniu: {e}')
        raise

def split_text_to_lines(fragment, max_words_per_line=3):
    """Dzieli tekst na linie po max_words_per_line słów"""
    words = fragment.split()
    lines = []
    for i in range(0, len(words), max_words_per_line):
        lines.append(" ".join(words[i:i + max_words_per_line]))
    return lines

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Render TikTok video with optional text")
    parser.add_argument("--tiktok_id", required=True, help="Unique ID for the TikTok")
    parser.add_argument("--text", default="", help="Text to overlay, separated by '/'")
    parser.add_argument("--font", default="Impact", help="Font name (e.g., Impact, Luckiest Guy, Anton, Comic Neue)")
    parser.add_argument("--font-size", default="60", help="Font size in pixels")
    parser.add_argument("--font-color", default="#FFFFFF", help="Font color in hex (e.g., #FFFFFF)")
    parser.add_argument("--stroke-color", default="black", help="Stroke color (e.g., black, #000000)")
    parser.add_argument("--stroke-width", default="2", help="Stroke width in pixels (e.g., 2)")
    parser.add_argument("--beats-per-change", default="1", help="Number of beats per video change (e.g., 1, 5, 10)")
    args = parser.parse_args()

    uploads_base_folder = os.path.join(os.path.dirname(__file__), "uploads")
    tiktok_folder = os.path.join(uploads_base_folder, args.tiktok_id)
    input_folder = os.path.join(tiktok_folder, "videos")
    output_folder = os.path.join(tiktok_folder, "resizedVideos")
    audio_folder = os.path.join(tiktok_folder, "music")
    final_output_folder = os.path.join(tiktok_folder, "ttFinalVideo")
    
    os.makedirs(output_folder, exist_ok=True)
    os.makedirs(final_output_folder, exist_ok=True)
    
    supported_extensions = ('.mov', '.mp4')
    input_files = [
        f for f in os.listdir(input_folder)
        if os.path.isfile(os.path.join(input_folder, f)) and f.lower().endswith(supported_extensions)
    ]
    
    if not input_files:
        print("[ERROR] Nie znaleziono plików .mov lub .mp4 w folderze videos")
        sys.exit(1)
    
    print(f"Znaleziono {len(input_files)} plików do przetworzenia: {input_files}")
    
    for idx, input_file in enumerate(input_files, 1):
        input_path = os.path.join(input_folder, input_file)
        output_filename = sanitize_filename(os.path.splitext(input_file)[0] + "_tiktok.mp4", output_folder)
        output_path = os.path.join(output_folder, output_filename)
        temp_file = f"temp_no_bars_{idx}.mp4"
        
        print(f"\nPrzetwarzanie pliku {idx}/{len(input_files)}: {input_file}")
        try:
            remove_black_bars_and_resize(input_path, output_path, temp_file)
        except Exception as e:
            print(f"[ERROR] Nie udało się przetworzyć pliku {input_file}: {e}")
            continue
        
        print("\n" + "="*50)
        print(f"WERYFIKACJA FINALNEGO PLIKU ({output_path}):")
        width, height, fps, pix_fmt, duration = get_video_info(output_path)
        if width and height:
            print(f"[OK] Finalne wideo: {width}x{height} {fps}FPS, format: {pix_fmt}")
        else:
            print(f"[ERROR] Nie udało się odczytać wymiarów finalnego pliku: {output_path}")
    
    clear_input_folder = True
    if clear_input_folder:
        print("\nCzyszczenie folderu videos...")
        for input_file in input_files:
            input_path = os.path.join(input_folder, input_file)
            try:
                os.remove(input_path)
                print(f"Usunięto oryginalny plik: {input_path}")
            except Exception as e:
                print(f"Nie udało się usunąć pliku {input_path}: {e}")
        print("[OK] Folder videos wyczyszczony!")
    
    concatenate_videos_with_music(
        output_folder,
        audio_folder,
        final_output_folder,
        text=args.text,
        font=args.font,
        font_size=int(args.font_size),
        font_color=args.font_color,
        stroke_color=args.stroke_color,
        stroke_width=int(args.stroke_width),
        beats_per_change=int(args.beats_per_change)
    )