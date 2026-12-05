#!/usr/bin/env python3
"""👂 Oído del copiloto: micrófono (por defecto el de la Quest vía WiVRn; o cualquier fuente con --mic) -> Whisper en CPU (sin GPU, sin API) -> copiloto :8841/evento.
- No escucha mientras el copiloto habla (y 0,8 s después), para que no se responda a sí mismo por el parlante.
- Detector de voz por energía con piso de ruido adaptable; frases de 0,4 a 15 s.
Uso:  python escucha.py [--mic NOMBRE_FUENTE] [--modelo small]
Variables: MIC (fuente PipeWire; por defecto la de WiVRn), WHISPER_CPU (modelo, def. small), HILOS (def. 4)
"""
import argparse, json, os, subprocess, sys, time, urllib.request
import numpy as np

ap = argparse.ArgumentParser()
ap.add_argument('--mic', default=os.environ.get('MIC', ''))
ap.add_argument('--modelo', default=os.environ.get('WHISPER_CPU', 'small'))
ap.add_argument('--hilos', type=int, default=int(os.environ.get('HILOS', 4)))
ap.add_argument('--copiloto', default='http://127.0.0.1:8841')
A = ap.parse_args()

RATE, FR = 16000, 480                      # 30 ms por cuadro
ALUCINA = ('gracias por ver', 'subtítulos realizados', 'subtitulos realizados', 'suscríbete', 'suscribete',
           'thanks for watching', 'thank you for watching', 'subtitles by', 'amara.org', 'gracias.', 'música')

def log(*a): print(time.strftime('%H:%M:%S'), '[oído]', *a, flush=True)

def fuente():
    if A.mic: return A.mic
    out = subprocess.run(['pactl', 'list', 'short', 'sources'], capture_output=True, text=True).stdout
    for line in out.splitlines():
        name = line.split('\t')[1]
        if 'wivrn' in name.lower() and not name.endswith('.monitor'):
            return name
    return ''

_hab = {'t': 0.0, 'v': False, 'fin': 0.0}
def copiloto_habla():
    """True si el copiloto está hablando o terminó hace < 0,8 s (consulta /level cada 0,2 s)."""
    now = time.time()
    if now - _hab['t'] > 0.2:
        _hab['t'] = now
        try:
            v = json.load(urllib.request.urlopen(A.copiloto + '/level', timeout=0.5)).get('speaking', False)
        except Exception:
            v = False
        if _hab['v'] and not v: _hab['fin'] = now
        _hab['v'] = v
    return _hab['v'] or now - _hab['fin'] < 0.8

def enviar(texto):
    body = json.dumps({'clave': 'voz', 'prio': 2, 'texto': texto,
                       'motivo': f"la conductora te habla en voz alta y te dice: «{texto}». Respondele directo a lo que dijo, "
                                 "en personaje, como una conversacion de verdad (si viene al caso, devuelvele una pregunta)."}).encode()
    req = urllib.request.Request(A.copiloto + '/evento', data=body, headers={'Content-Type': 'application/json'})
    urllib.request.urlopen(req, timeout=3).read()

def main():
    from faster_whisper import WhisperModel
    log(f'cargando Whisper {A.modelo} en CPU ({A.hilos} hilos, int8)…')
    model = WhisperModel(A.modelo, device='cpu', compute_type='int8', cpu_threads=A.hilos)
    while True:
        src = fuente()
        if not src:
            log('no veo el micrófono de WiVRn (¿gafas conectadas y micrófono activado en WiVRn? o usa --mic); reintento en 5 s')
            time.sleep(5); continue
        log('escuchando', src)
        p = subprocess.Popen(['parec', f'--device={src}', '--format=s16le', f'--rate={RATE}', '--channels=1', '--raw',
                              '--latency-msec=60'], stdout=subprocess.PIPE)
        piso, voz, silencio, activo, ruido_on = 200.0, [], 0, False, 0
        try:
            while True:
                b = p.stdout.read(FR * 2)
                if not b or len(b) < FR * 2:
                    log('se cortó el micrófono'); break
                x = np.frombuffer(b, np.int16).astype(np.float32)
                rms = float(np.sqrt(np.mean(x * x)) + 1e-6)
                if copiloto_habla():
                    voz, activo, silencio, ruido_on = [], False, 0, 0
                    continue
                if not activo:
                    piso = 0.97 * piso + 0.03 * rms if rms < piso * 2.5 else piso
                    ruido_on = ruido_on + 1 if rms > max(piso * 3.0, 350) else 0
                    voz.append(x); voz = voz[-10:]          # 300 ms previos para no cortar el inicio
                    if ruido_on >= 3: activo, silencio = True, 0
                    continue
                voz.append(x)
                silencio = silencio + 1 if rms < max(piso * 2.0, 250) else 0
                dur = len(voz) * FR / RATE
                if silencio * FR / RATE >= 0.7 or dur >= 15:
                    audio = np.concatenate(voz) / 32768.0
                    voz, activo, ruido_on = [], False, 0
                    if dur < 0.6: continue
                    t0 = time.time()
                    segs, _ = model.transcribe(audio, language='es', beam_size=1, vad_filter=True,
                                               condition_on_previous_text=False)
                    segs = [s for s in segs if s.no_speech_prob < 0.6]
                    texto = ' '.join(s.text.strip() for s in segs).strip()
                    if len(texto) < 2 or any(h in texto.lower() for h in ALUCINA):
                        continue
                    log(f'«{texto}»  ({dur:.1f} s de voz, {time.time() - t0:.1f} s en transcribir)')
                    try: enviar(texto)
                    except Exception as e: log('no pude avisarle al copiloto:', e)
        finally:
            p.kill()
        time.sleep(2)

if __name__ == '__main__':
    try: main()
    except KeyboardInterrupt: pass
