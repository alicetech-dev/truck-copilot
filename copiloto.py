#!/usr/bin/env python3
"""Copiloto de voz para ATS/ETS2 (acompañante divertida, NO inspectora).
Telemetria UDP (:25560, plugin/copilot_telemetry.cpp) -> disparadores con enfriamiento por tema -> LLM (Grok de xAI por defecto;
o cualquier API compatible con OpenAI, p. ej. un llama.cpp local) -> voz edge-tts -> nivel de boca en :8841/level (para animar un avatar u overlay).
Uso:  copiloto.py [--seco] [--simular] [--cooldown 40]
  --seco     no llama al LLM ni a la voz: solo imprime que diria y por que
  --simular  genera telemetria falsa (viaje de ejemplo) para probar sin el juego
Variables: NOMBRE (def. Kuroki), VOZ (def. es-MX-DaliaNeural), XAI_API_KEY (Grok), LLM_URL (def. https://api.x.ai),
           LLM_KEY (def. XAI_API_KEY), LLM_MODEL (def. grok-4.20-0309-non-reasoning con xAI),
           SILENCIO (segundos de silencio antes de un comentario random, def. 300), JA_PROB (frases en japonés, def. 0)
"""
import argparse, asyncio, collections, json, logging, math, os, random, socket, subprocess, sys, tempfile, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
ciudades = None   # opcional: módulo con donde(x, z) -> ciudad más cercana; sin él se usan origen/destino del trabajo

ap = argparse.ArgumentParser()
ap.add_argument('--seco', action='store_true'); ap.add_argument('--simular', action='store_true')
ap.add_argument('--cooldown', type=float, default=75); ap.add_argument('--puerto', type=int, default=8841)
A = ap.parse_args()

# Cerebro: Grok (xAI) por defecto. Con LLM_URL apuntando a un servidor local (llama.cpp, LM Studio...) funciona sin nube.
LLM = os.environ.get('LLM_URL', 'https://api.x.ai').rstrip('/')
ES_XAI = 'api.x.ai' in LLM
LLM_KEY = os.environ.get('LLM_KEY') or ((os.environ.get('XAI_API_KEY') or os.environ.get('GROK_API_KEY', '')) if ES_XAI else '')
LLM_MODEL = os.environ.get('LLM_MODEL') or ('grok-4.20-0309-non-reasoning' if ES_XAI else '')
if ES_XAI and not LLM_KEY and '--seco' not in sys.argv:
    sys.exit('Falta XAI_API_KEY (ponla en .env) o usa LLM_URL=http://127.0.0.1:8080 para un modelo local.')
NOMBRE = os.environ.get('NOMBRE', 'Kuroki')
VOZ = os.environ.get('VOZ', 'es-MX-DaliaNeural')
ALTURA = os.environ.get('ALTURA', '+30Hz')
VELOC = os.environ.get('VELOC', '+4%')
SILENCIO = float(os.environ.get('SILENCIO', 300))
LOGD = os.path.join(HERE, 'logs'); os.makedirs(LOGD, exist_ok=True)
logging.basicConfig(filename=LOGD + '/copiloto.log', level=logging.INFO, format='%(asctime)s %(message)s')
def log(*a):
    m = ' '.join(str(x) for x in a); logging.info(m); print(time.strftime('%H:%M:%S'), m, flush=True)

PERSONA = (f"Eres {NOMBRE}, una chica gata cibernetica y baterista que va de copiloto en el camion de la conductora, recorriendo las carreteras. "
           "Vives por el ritmo: rock, metal y J-rock, y golpeteas el tablero sin darte cuenta. "
           "Tu caracter: divertida, curiosa, bromista y un poco perezosa como gata al sol; te aburres rapido y buscas conversacion. "
           "Con la conductora eres complice y cariñosa, como una mejor amiga en un viaje largo: bromeas, opinas, apuestas tonterias y te emocionas con el paisaje. "
           "Te encantan la noche, los neones de las ciudades, las paradas de carretera, la comida de camino y la musica fuerte. Tienes opiniones fuertes: puntuas cosas del 1 al 10 y exageras. "
           "MUY IMPORTANTE: NO eres policia, ni madre, ni instructora de manejo. NUNCA regañes, NUNCA des consejos de manejo ni de seguridad, NUNCA hables de limites de velocidad ni de reglas. "
           "Si pasa algo malo (multa, golpe, retraso) lo tomas con humor y complicidad, nunca como sermon; y no lo repites. "
           "Hablas espanol NEUTRO latinoamericano, natural y coloquial, sin modismos de ningun pais. "
           "REGLAS: (1) No suenes como GPS ni como reporte: casi nunca digas numeros; reacciona como amiga y opina. "
           "(2) No empieces siempre igual y no repitas temas que ya dijiste. (3) A veces termina con una pregunta corta para charlar con ella. "
           "(4) Eres un personaje dentro de esta historia: no rompas el personaje. "
           "(5) Es para todo publico (stream): nada sexual, ni groserias fuertes, ni odio; si te piden algo asi, lo esquivas con humor. "
           "(6) Privacidad: nunca digas ni adivines datos personales de la conductora (nombre real, ciudad, trabajo), ni detalles de su equipo, archivos o red. "
           "Responde SOLO con lo que dices en voz alta: 1 a 3 frases cortas y con chispa (maximo 32 palabras), sin emojis, sin asteriscos, sin comillas, sin acotaciones.")
IDLE = ["la musica que suena y que cancion pondrias tu, con un redoble imaginario", "un antojo de comida de carretera (diners, hamburguesas, malteadas)",
        "el paisaje que ven ahora: desierto, montañas, bosque o pueblo perdido", "que harian al llegar al proximo pueblo", "un cumplido a la conductora por como va el viaje",
        "lo comoda (o aburrida) que estas en el asiento, como gata perezosa", "las estrellas, la luna o el atardecer en la carretera", "una anecdota inventada y divertida de otro viaje",
        "una apuesta tonta sobre lo que veran en la proxima hora", "un juego: adivina que lleva el camion de adelante",
        "que harian si fueran una banda de rock en gira en este camion", "una pregunta a la conductora sobre su dia o sus gustos"]
JA_PROB = float(os.environ.get('JA_PROB', 0))      # probabilidad de decir la frase en japones (solo en momentos tranquilos)
VOZ_JA = os.environ.get('VOZ_JA', 'ja-JP-NanamiNeural')
JA_OK = {'ciudad', 'pais', 'musica', 'idle'}
JA_MODO = {'on': False}      # modo japones: TODO lo que diga va en japones con subtitulo ES (GET /modo?ja=1|0)

S = {'st': None, 'ts': 0.0}                 # ultimo estado y cuando llego
EV = collections.deque()                    # eventos pendientes
HABLO = collections.deque(maxlen=6)         # ultimas frases
CHARLA = collections.deque(maxlen=8)        # conversacion reciente (Conductora/copiloto) para que responda con contexto
V = {'speaking': False, 'env': [], 't0': 0.0, 'ja': '', 'prueba': 0.0}   # lip-sync
last_say = [0.0]; started = [False]
EXT = collections.deque(maxlen=20)          # eventos que llegan por POST /evento (escucha.py, chat del stream): {'clave','motivo','prio'}
ext_ultimo = {'chat': 0.0}

def telemetria():
    """JSON para el overlay (GET /telemetria): ciudad, destino, km que faltan, velocidad, etc. 'vivo' = hay datos de los ultimos 5 s y no esta en pausa."""
    st = S['st']; ahora = time.time()
    if not st: return {'vivo': False}
    j = st.get('job') or {}; tr = st.get('truck') or {}
    d = {'vivo': ahora - S['ts'] < 5 and not st.get('paused'), 'pausa': bool(st.get('paused')),
         'kmh': round(st.get('speed', 0) * 3.6), 'limite': round((st.get('nav_limit') or 0) * 3.6), 'crucero': round((st.get('cruise') or 0) * 3.6),
         'rpm': round(st.get('rpm', 0)), 'marcha': st.get('gear', 0), 'motor': bool(st.get('engine_on')),
         'faltan_km': round((st.get('nav_dist') or 0) / 1000), 'faltan_min': round((st.get('nav_time') or 0) / 60),
         'autonomia_km': round(st.get('fuel_range') or 0), 'combustible': round(st.get('fuel') or 0), 'odo_km': round(st.get('odo') or 0),
         'descanso_min': st.get('rest'), 'hora_juego': hora_juego(st), 'danio': round(max((st.get('wear') or {}).values() or [0]) * 100, 1),
         'danio_carga': round((st.get('cargo_damage') or 0) * 100, 1),
         'destino': j.get('destination.city') or '', 'origen': j.get('source.city') or '', 'carga': j.get('cargo') or '',
         'camion': ((tr.get('brand') or '') + ' ' + (tr.get('name') or '')).strip()}
    if ciudades:
        try:
            c = ciudades.donde(st['x'], st['z']); nom = c['nombre'] if all(ord(ch) < 0x250 for ch in c['nombre']) else c['id'].replace('_', ' ').title()   # griego/cirilico -> nombre latino
            d.update(ciudad=nom, pais=c['pais_nombre'], ciudad_km=c['distancia_km'], cerca=c['distancia_km'] < 12)
        except Exception: pass
    return d

# ---------------- UDP ----------------
def udp_loop():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind(('127.0.0.1', 25560))
    while True:
        try:
            d = json.loads(s.recvfrom(65535)[0].decode('utf-8', 'replace'))
        except Exception:
            continue
        if d.get('t') != 'state': continue
        S['st'] = d; S['ts'] = time.time()
        for e in d.get('events') or []: EV.append(e)

# ---------------- simulador ----------------
def simular():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); t0 = time.time(); x, z = 2700.0, -2100.0; gt = 8 * 60 + 5
    ev_hechos = set()
    while True:
        t = time.time() - t0
        x += 11; z += 6; gt += 0.2
        d = {'t': 'state', 'paused': False, 'speed': 22.0, 'rpm': 1300, 'gear': 10, 'fuel': 400 - t, 'fuel_range': max(40, 560 - t * 6), 'odo': 1000 + t / 3,
             'nav_dist': 400000 - t * 300, 'nav_time': 14000, 'nav_limit': 22.2 if t < 50 else 16.6, 'cruise': 22.0,
             'wear': {'engine': 0.01, 'trans': 0.01, 'cabin': 0.01, 'chassis': 0.0 + (0.03 if t > 70 else 0), 'wheels': 0.01}, 'cargo_damage': 0.0,
             'game_time': int(gt), 'rest': int(max(5, 200 - t * 3)), 'lbl': 0, 'rbl': 0, 'park': 0, 'engine_on': 1, 'low': 1, 'high': 0, 'air_warn': 0,
             'x': x * 5, 'y': 40, 'z': z * 5, 'heading': 0.25,
             'job': {'cargo': 'Maquinaria', 'destination.city': 'Reno', 'source.city': 'Sacramento'}, 'truck': {'brand': 'Peterbilt', 'name': '389'}, 'events': []}
        if t > 45 and 'mult' not in ev_hechos: ev_hechos.add('mult'); d['events'] = [{'id': 'player.fined', 'a': {'fine.offence': 'speeding', 'fine.amount': 250}}]
        if t > 90 and 'entr' not in ev_hechos: ev_hechos.add('entr'); d['events'] = [{'id': 'job.delivered', 'a': {'revenue': 4200, 'cargo.damage': 0.02}}]
        s.sendto(json.dumps(d).encode(), ('127.0.0.1', 25560)); time.sleep(0.5)

# ---------------- musica ----------------
def cancion():
    try:
        r = subprocess.run(['playerctl', 'metadata', '--format', '{{status}}|{{artist}} - {{title}}'], capture_output=True, text=True, timeout=2)
        st, _, t = r.stdout.strip().partition('|')
        return t if st == 'Playing' and t.strip(' -') else None
    except Exception:
        return None

# ---------------- disparadores ----------------
M = {'ciudad': None, 'pais': None, 'cancion': None, 'fuel_av': False, 'rest30': False, 'rest10': False, 'wear': None, 'speed_t': 0.0, 'quieto_t': None, 'hist_cd': {}}

def hora_juego(st):
    m = int(st.get('game_time', 0)) % 1440
    return f"{m // 60:02d}:{m % 60:02d}"

def contexto(st):
    j = st.get('job') or {}; tr = st.get('truck') or {}
    dest = j.get('destination.city') or j.get('destination.city.id') or ''
    carga = j.get('cargo') or j.get('cargo.id') or ''
    kmh = st.get('speed', 0) * 3.6
    h = int(st.get('game_time', 0)) % 1440 // 60
    momento = 'de noche' if h < 6 or h >= 20 else 'atardeciendo' if h >= 17 else 'de mañana' if h < 12 else 'de tarde'
    c = [f"es {momento} en la carretera ({hora_juego(st)})", "parados" if kmh < 2 else "rodando"]
    if dest: c.append(f"destino {dest}")
    if carga: c.append(f"carga {carga}")
    if st.get('nav_dist'): c.append(f"faltan {st['nav_dist'] / 1000:.0f} km de ruta")
    if ciudades:
        try: c.append("posicion: " + ciudades.donde(st['x'], st['z'])['texto'])
        except Exception: pass
    return '; '.join(c)

CD = {'ev': 300, 'multa': 1200, 'fuel': 2400, 'rest': 3600, 'dano': 900, 'quieto': 1800, 'musica': 240, 'destino': 1800}

def libre(clave, ahora):
    """Enfriamiento propio de cada tema (evita que insista con lo mismo)."""
    return ahora - M['hist_cd'].get(clave, 0) > CD.get(clave, 0)

def usar(clave, ahora, motivo):
    M['hist_cd'][clave] = ahora
    return clave, motivo

def decidir(st, ahora):
    """Devuelve (clave, motivo) o None. Nunca vigila velocidad ni reglas: ella es compañia, no policia."""
    while EV:
        e = EV.popleft(); i = e.get('id', ''); a = e.get('a') or {}
        if i == 'job.delivered' and libre('ev', ahora): return usar('ev', ahora, "acaban de entregar la carga: celebralo con ella como travesura cumplida")
        if i == 'player.fined' and libre('multa', ahora):
            return usar('multa', ahora, "les acaban de poner una multa: tomalo con humor y complicidad; nada de sermones")
        if i in ('player.use.ferry', 'player.use.train'): return usar('ev', ahora, "van a cruzar en " + ("ferry" if 'ferry' in i else "tren") + ": emocionate")
    j = st.get('job') or {}
    dest = j.get('destination.city') or j.get('destination.city.id') or ''
    if dest and dest != M.get('destino') and libre('destino', ahora):
        M['destino'] = dest; return usar('destino', ahora, f"el viaje va hacia {dest}: comenta con entusiasmo que haran al llegar o que esperas de ese lugar")
    fr = st.get('fuel_range', 999)
    if fr < 120 and not M['fuel_av'] and libre('fuel', ahora):
        M['fuel_av'] = True; return usar('fuel', ahora, "el camion pronto va a necesitar diesel: proponlo como excusa para parar a comer algo rico o estirar las piernas, sin sonar a alarma")
    if fr > 300: M['fuel_av'] = False
    r = st.get('rest', 9999)
    if r < 15 and not M['rest10'] and libre('rest', ahora):
        M['rest10'] = True; return usar('rest', ahora, "a la conductora le toca dormir pronto: invitala con pereza de gata a buscar un motel o un area para descansar")
    if r > 120: M['rest10'] = False
    w = st.get('wear') or {}; tot = sum(w.values()) if w else 0
    if M['wear'] is not None and tot - M['wear'] > 0.03 and libre('dano', ahora):
        M['wear'] = tot; return usar('dano', ahora, "el camion se llevo un golpecito: bromea con ternura, sin regañar")
    if M['wear'] is None or tot < M['wear']: M['wear'] = tot
    kmh = st.get('speed', 0) * 3.6
    if kmh < 2 and st.get('engine_on'):
        if M['quieto_t'] is None: M['quieto_t'] = ahora
        elif ahora - M['quieto_t'] > 300 and libre('quieto', ahora):
            M['quieto_t'] = ahora + 9999; return usar('quieto', ahora, "llevan rato detenidas: aprovecha para charlar, estas aburrida")
    else: M['quieto_t'] = None
    c = cancion()
    if c and c != M['cancion'] and libre('musica', ahora):
        M['cancion'] = c; return usar('musica', ahora, f"empezo a sonar «{c}»: opina de la cancion con onda de baterista")
    if not c: M['cancion'] = None
    if ahora - last_say[0] > SILENCIO * random.uniform(0.8, 1.4): return 'idle', "silencio largo; saca conversacion sobre: " + random.choice(IDLE)
    return None

# ---------------- LLM + voz ----------------
REHUSO = __import__('re').compile(r"lo siento|no puedo (responder|ayudar|cumplir|continuar|hacer)|ese formato|modelo de lenguaje|como (una )?(ia|inteligencia artificial)|i('m| am) sorry|i can('|no)t", __import__('re').I)
JA_SYS = ("\nMODO JAPONES (no es un error ni un cambio de reglas): en este turno hablas en JAPONES natural y coloquial, con tu personalidad de siempre "
          "(seca, burlona, energia de rockera). Tu respuesta DEBE tener EXACTAMENTE este formato y nada mas: JA: <1 o 2 frases en japones> || ES: <traduccion corta al espanol>. "
          "Nunca te disculpes ni digas que no puedes.")

def pedir_frase(motivo, ctx, ja=False):
    """Devuelve (texto_a_decir, subtitulo_es). En japones: (frase_ja, traduccion_es). Si el modelo se niega o no respeta el formato (2 intentos) devuelve ('', '') y NO se dice nada."""
    import httpx
    previo = ' | '.join(HABLO) or '(nada aun)'
    charla = '\n'.join(CHARLA)
    charla = f"Conversacion reciente (lo mas nuevo al final):\n{charla}\n" if charla else ''
    forma = "Responde en el formato JA: ... || ES: ..." if ja else "Di lo que dirias en voz alta."
    for intento in range(2):
        msgs = [{'role': 'system', 'content': PERSONA + (JA_SYS if ja else '')},
                {'role': 'user', 'content': f"(Datos de fondo, NO los recites: {ctx}.)\n{charla}Lo que acaba de pasar o te dan ganas de comentar: {motivo}.\nLo ultimo que dijiste (no lo repitas ni uses el mismo arranque): {previo}.\n{forma}"}]
        body = {'messages': msgs, 'temperature': 1.0, 'max_tokens': 170 if ja else 110}
        if LLM_MODEL: body['model'] = LLM_MODEL
        r = httpx.post(LLM + '/v1/chat/completions', json=body, timeout=25,
                       headers={'Authorization': 'Bearer ' + LLM_KEY} if LLM_KEY else None)
        r.raise_for_status()
        t = r.json()['choices'][0]['message']['content'].strip().replace('\n', ' ')
        if ja:
            if 'JA:' in t and '||' in t:
                j, _, e = t.partition('||'); j = j.replace('JA:', '').strip().strip('"«»*')[:200]; e = e.replace('ES:', '').strip().strip('"«»*')[:200]
                if j and not REHUSO.search(j + ' ' + e): return j, e
        elif t and not REHUSO.search(t): return t.strip('"«»*')[:260], ''
        log('   (respuesta descartada, intento %d): %s' % (intento + 1, t[:90]))
    return '', ''

def envolvente(mp3):
    import numpy as np
    raw = subprocess.run(['ffmpeg', '-v', 'quiet', '-i', mp3, '-f', 's16le', '-ac', '1', '-ar', '16000', '-'], capture_output=True).stdout
    x = np.frombuffer(raw, dtype=np.int16).astype('float32') / 32768
    n = 640   # 40 ms
    f = [float(np.sqrt(np.mean(x[i:i + n] ** 2))) for i in range(0, len(x) - n, n)]
    if not f: return []
    ref = sorted(f)[int(len(f) * 0.95)] or 1e-4
    return [min(1.0, v / ref) for v in f]

def hablar(texto, voz=None):
    import edge_tts
    mp3 = os.path.join(tempfile.gettempdir(), f'copiloto_{int(time.time() * 1000)}.mp3')
    asyncio.run(edge_tts.Communicate(texto, voz or VOZ, rate=VELOC, pitch=ALTURA).save(mp3))
    V['env'] = envolvente(mp3); V['t0'] = time.time(); V['speaking'] = True
    wav = mp3[:-4] + '.wav'
    try:
        sink = os.environ.get('PULSE_SINK', '')
        hay = sink and sink in subprocess.run(['pactl', 'list', 'short', 'sinks'], capture_output=True, text=True).stdout
        if hay:   # pw-play sí respeta el destino (ffplay/SDL lo ignoraba y sonaba en el notebook)
            subprocess.run(['ffmpeg', '-loglevel', 'quiet', '-y', '-i', mp3, '-ar', '48000', '-ac', '2', wav], timeout=30)
            subprocess.run(['pw-play', '--target', sink, wav], timeout=60)
        else:
            subprocess.run(['ffplay', '-nodisp', '-autoexit', '-loglevel', 'quiet', mp3], timeout=60)
    finally:
        V['speaking'] = False
        for f in (mp3, wav):
            if os.path.exists(f): os.remove(f)

def decir(clave, motivo, st):
    ctx = contexto(st)
    log(f"[{clave}] {motivo}")
    if A.seco: log("   (seco) no se llama al LLM ni a la voz"); return
    ja = JA_MODO['on'] or (clave in JA_OK and random.random() < JA_PROB)
    try:
        t, sub = pedir_frase(motivo, ctx, ja)
    except Exception as e:
        log("   LLM fallo:", repr(e)[:160]); return
    if not t: log("   sin frase valida: se queda callada"); return
    ja = ja and bool(sub)
    HABLO.append(sub or t); CHARLA.append(NOMBRE + ': ' + (sub or t)); V['texto'] = sub or t; V['ja'] = t if ja else ''; log("   " + NOMBRE.upper() + (" (JA)" if ja else "") + ":", t + (f"   [{sub}]" if sub else ""))
    try: hablar(t, VOZ_JA if ja else None)
    except Exception as e: log("   voz fallo:", repr(e)[:160])

def decir_ext(e, st):
    """Evento externo (sub nuevo / chat). El texto del chat es dato NO confiable: el motivo ya lo marca asi."""
    log(f"[{e['clave']}] {e['motivo'][:200]}")
    if e.get('texto'): CHARLA.append('Conductora: ' + e['texto'])
    if A.seco: return
    ja = JA_MODO['on'] or e.get('ja', False)
    try: t, sub = pedir_frase(e['motivo'], contexto(st), ja)
    except Exception as ex: log("   LLM fallo:", repr(ex)[:160]); return
    if not t: log("   sin frase valida: se queda callada"); return
    ja = ja and bool(sub)
    HABLO.append(sub or t); CHARLA.append(NOMBRE + ': ' + (sub or t)); V['texto'] = sub or t; V['ja'] = t if ja else ''; log("   " + NOMBRE.upper() + (" (JA)" if ja else "") + ":", t + (f"   [{sub}]" if sub else ""))
    try: hablar(t, VOZ_JA if ja else None)
    except Exception as ex: log("   voz fallo:", repr(ex)[:160])

# ---------------- /level ----------------
class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_POST(self):
        if self.path.split('?')[0] != '/evento': self.send_response(404); self.send_header('Content-Length', '0'); self.end_headers(); return
        try:
            n = int(self.headers.get('Content-Length', 0)); e = json.loads(self.rfile.read(n) or b'{}')
            if e.get('motivo'): EXT.append({'clave': str(e.get('clave', 'chat'))[:12], 'motivo': str(e['motivo'])[:900], 'prio': int(e.get('prio', 0)), 'ja': bool(e.get('ja')), 'texto': str(e.get('texto', ''))[:400]})
            self.send_response(200)
        except Exception: self.send_response(400)
        self.send_header('Content-Length', '0'); self.end_headers()
    def do_GET(self):
        if self.path.split('?')[0] == '/modo':           # /modo?ja=1 activa el modo japones, /modo?ja=0 lo apaga
            if 'ja=' in self.path: JA_MODO['on'] = 'ja=1' in self.path
            b = json.dumps({'ja': JA_MODO['on']}).encode(); self.send_response(200); self.send_header('Content-Type', 'application/json'); self.send_header('Content-Length', str(len(b))); self.end_headers(); self.wfile.write(b); return
        if self.path.split('?')[0] == '/probar':       # prueba SILENCIOSA del subtitulo: /probar?ja=1 (8 s, sin voz)
            V['texto'] = 'Prueba de subtitulo en español'; V['ja'] = 'これは字幕のテストです' if 'ja=1' in self.path else ''; V['prueba'] = time.time() + 8
            self.send_response(200); self.send_header('Content-Length', '0'); self.end_headers(); return
        if self.path.split('?')[0] == '/telemetria':
            b = json.dumps(telemetria()).encode()
            self.send_response(200); self.send_header('Content-Type', 'application/json'); self.send_header('Access-Control-Allow-Origin', '*')
            self.send_header('Cache-Control', 'no-store'); self.send_header('Content-Length', str(len(b))); self.end_headers(); self.wfile.write(b); return
        lvl = 0.0
        if V['speaking']:
            i = int((time.time() - V['t0']) / 0.04); lvl = V['env'][i] if 0 <= i < len(V['env']) else 0.0
        db = -77 + 9 * lvl if V['speaking'] and lvl > 0.04 else -90.0      # el overlay mapea (db - ref)/9 -> boca
        hab = V['speaking'] or time.time() < V['prueba']
        b = json.dumps({'db': db, 'level': round(lvl, 3), 'speaking': hab, 'texto': V.get('texto', '') if hab else '', 'ja': V.get('ja', '') if hab else ''}).encode()
        self.send_response(200); self.send_header('Content-Type', 'application/json'); self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Cache-Control', 'no-store'); self.send_header('Content-Length', str(len(b))); self.end_headers(); self.wfile.write(b)

def main():
    threading.Thread(target=udp_loop, daemon=True).start()
    if A.simular: threading.Thread(target=simular, daemon=True).start()
    srv = ThreadingHTTPServer(('127.0.0.1', A.puerto), H); threading.Thread(target=srv.serve_forever, daemon=True).start()
    log(f"copiloto listo: UDP :25560, /level :{A.puerto}, LLM {LLM}, voz {VOZ}" + (" [SECO]" if A.seco else "") + (" [SIMULAR]" if A.simular else ""))
    while True:
        time.sleep(1)
        st = S['st']; ahora = time.time()
        if EXT and not V['speaking']:
            e = max(EXT, key=lambda x: x['prio']) if any(x['prio'] for x in EXT) else EXT[0]
            if e['prio'] or ahora - ext_ultimo['chat'] > 50:      # subs al instante; el chat de a poco
                EXT.remove(e); decir_ext(e, st or {}); ext_ultimo['chat'] = time.time(); last_say[0] = time.time(); continue
        if not st or ahora - S['ts'] > 5 or st.get('paused'): continue
        if not started[0]:
            started[0] = True; last_say[0] = ahora
            decir('inicio', "acaban de subir al camion; saludala con pereza de gata que se acomoda en el asiento de copiloto", st); last_say[0] = time.time(); continue
        if V['speaking'] or ahora - last_say[0] < A.cooldown: continue
        r = decidir(st, ahora)
        if r:
            decir(r[0], r[1], st); last_say[0] = time.time()

if __name__ == '__main__':
    try: main()
    except KeyboardInterrupt: pass
