import ffmpeg
import sys
import re
import math
import os

#zmieniac fimiki w petli
def get_video_info(input_path):
    """Pobiera informacje o wideo"""
    try:
        probe = ffmpeg.probe(input_path)
        video_stream = next((stream for stream in probe['streams'] if stream['codec_type'] == 'video'), None)
        
        if video_stream:
            width = int(video_stream['width'])
            height = int(video_stream['height'])
            pix_fmt = video_stream.get('pix_fmt', 'yuv420p')
            
            # Pobieranie FPS
            if 'r_frame_rate' in video_stream:
                fps_str = video_stream['r_frame_rate']
                if '/' in fps_str:
                    num, den = fps_str.split('/')
                    fps = float(num) / float(den)
                else:
                    fps = float(fps_str)
            else:
                fps = 60.0
            
            return width, height, fps, pix_fmt
        
        return None, None, 60.0, 'yuv420p'
        
    except Exception as e:
        print(f"Błąd przy odczycie informacji o wideo: {e}")
        return None, None, 60.0, 'yuv420p'

def remove_black_bars(input_path, output_path):
    """KROK 1: Usuwa czarne pasy i zapisuje plik pośredni"""
    try:
        print("KROK 1: Usuwanie czarnych pasów...")
        
        # Analiza czarnych pasów
        probe = ffmpeg.input(input_path, ss=0, t=10)
        cropdetect_output = (
            ffmpeg.output(probe, "null", f='null', vf='cropdetect=24:16:0')
            .overwrite_output()
            .run(capture_stdout=True, capture_stderr=True)
        )

        # Parsowanie crop
        matches = re.findall(r'crop=(\d+:\d+:\d+:\d+)', cropdetect_output[1].decode('utf-8'))
        if matches:
            crop_filter = matches[-1]
            print(f"Wykryto czarne pasy: {crop_filter}")
            
            # Usuwanie czarnych pasów - UPROSZCZONE DLA SZYBKOŚCI
            (
                ffmpeg.input(input_path)
                .output(
                    output_path, 
                    vf=f"crop={crop_filter}",
                    **{
                        'c:v': 'libx264',
                        'preset': 'fast',       # SZYBKI preset
                        'crf': '23',            # Trochę wyższe CRF dla szybkości
                        'r': 60,
                        'vsync': 'cfr',
                        'pix_fmt': 'yuv420p',   # WYMUSZENIE 8-bit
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
    """
    Oblicza parametry skalowania do formatu 1080x1920 (9:16)
    """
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
    """KROK 2: Skalowanie do formatu TikTok 1080x1920 - POPRAWIONE"""
    try:
        print("KROK 2: Skalowanie do formatu 1080x1920...")
        
        # Pobierz informacje o wideo PO usunięciu pasów
        width, height, fps, pix_fmt = get_video_info(input_path)
        if width is None:
            print("Błąd: Nie udało się odczytać wymiarów wideo")
            return
            
        print(f"Wideo po usunięciu pasów: {width}x{height} {fps}FPS, format: {pix_fmt}")
        
        # Oblicz parametry skalowania
        scale_width, scale_height, need_padding = calculate_scale_params(width, height, target_width, target_height)
        
        # Budowanie filtrów
        filters = [f"scale={scale_width}:{scale_height}:flags=lanczos"]
        
        if need_padding:
            x_offset = f"({target_width}-iw)/2"
            y_offset = f"({target_height}-ih)/2"
            pad_filter = f"pad={target_width}:{target_height}:{x_offset}:{y_offset}:black"
            filters.append(pad_filter)
            print(f"Dodano czarne pasy do {target_width}x{target_height}")
        
        final_filter = ",".join(filters)
        print(f"Finalny filtr: {final_filter}")
        
        # Skalowanie - POPRAWIONE PARAMETRY
        (
            ffmpeg.input(input_path)
            .output(
                output_path, 
                vf=final_filter,
                **{
                    'r': 60,
                    'vsync': 'cfr',
                    'c:v': 'libx264',
                    'preset': 'fast',           # SZYBKI preset
                    'crf': '23',                # Wyższe CRF = szybsze kodowanie
                    'pix_fmt': 'yuv420p',       # WYMUSZENIE 8-bit (kompatybilne)
                    'profile:v': 'high',        # Teraz zadziała bo mamy 8-bit
                    'c:a': 'aac',
                    'b:a': '192k',
                    'movflags': '+faststart'
                }
            )
            .overwrite_output()
            .run()
        )
        
        print(f"Gotowe! Zapisano do {output_path}")
        
        # Weryfikacja
        final_width, final_height, final_fps, final_pix_fmt = get_video_info(output_path)
        if final_width and final_height:
            print(f"Wymiary wynikowe: {final_width}x{final_height} {final_fps}FPS")
            if final_width == target_width and final_height == target_height:
                print("✓ Sukces: Wymiary docelowe 1080x1920 osiągnięte!")
        
    except ffmpeg.Error as e:
        print('Błąd FFmpeg przy skalowaniu:', e.stderr.decode() if e.stderr else str(e))
        raise
    except Exception as e:
        print(f'Inny błąd przy skalowaniu: {e}')
        raise

def remove_black_bars_and_resize(input_path, final_output_path):
    """Główna funkcja: najpierw usuwa pasy, potem skaluje"""
    try:
        # Plik pośredni bez czarnych pasów
        temp_file = "temp_no_bars.mp4"
        
        # KROK 1: Usuń czarne pasy
        print("Rozpoczynam KROK 1...")
        bars_removed = remove_black_bars(input_path, temp_file)
        
        if bars_removed:
            print("✓ Czarne pasy usunięte pomyślnie")
        else:
            print("✓ Brak czarnych pasów do usunięcia")
        
        # KROK 2: Skaluj do formatu TikTok
        print("Rozpoczynam KROK 2...")
        resize_to_tiktok(temp_file, final_output_path)
        
        # Sprzątanie
        try:
            if os.path.exists(temp_file):
                os.remove(temp_file)
                print(f"Usunięto plik tymczasowy: {temp_file}")
        except Exception as e:
            print(f"Uwaga: Nie udało się usunąć pliku tymczasowego: {temp_file}")
        
        print("✓ Przetwarzanie zakończone pomyślnie!")
        
    except Exception as e:
        print(f'Błąd: {e}')
        try:
            if os.path.exists(temp_file):
                os.remove(temp_file)
        except:
            pass
        sys.exit(1)

if __name__ == "__main__":
    input_file = "input.MOV"   
    output_file = "output_tiktok.mp4" 
    
    remove_black_bars_and_resize(input_file, output_file)
    
    # Weryfikacja finalna
    print("\n" + "="*50)
    print("WERYFIKACJA FINALNEGO PLIKU:")
    width, height, fps, pix_fmt = get_video_info(output_file)
    if width and height:
        print(f"✓ Finalne wideo: {width}x{height} {fps}FPS, format: {pix_fmt}")
    else:
        print("✗ Nie udało się odczytać wymiarów finalnego pliku")

        #2 ctrl z