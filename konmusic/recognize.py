"""Reconocer una canción con el micrófono (servicio AudD) y mostrar los resultados."""
import io
import json
import threading
import urllib.error
import urllib.request
import uuid
import wave
import webbrowser

ENDPOINT = "https://api.audd.io/"
RATE = 16000
SECONDS = 10


def make_wav(pcm: bytes) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(pcm)
    return buf.getvalue()


def record(seconds, progress_cb, cancel_event):
    """Graba del micrófono (PCM 16 bits, mono). Devuelve None si se cancela."""
    import sounddevice as sd  # se importa aquí para que el resto funcione sin micrófono
    total = RATE * 2 * seconds
    frames = bytearray()
    with sd.RawInputStream(samplerate=RATE, channels=1, dtype="int16", blocksize=1600) as stream:
        while len(frames) < total and not cancel_event.is_set():
            data, _overflow = stream.read(1600)
            frames += bytes(data)
            progress_cb(min(len(frames) / total, 1.0))
    return None if cancel_event.is_set() else bytes(frames)


def build_multipart(fields, file_field, filename, content, ctype):
    boundary = "----KonMusic" + uuid.uuid4().hex
    parts = []
    for k, v in fields.items():
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode())
    parts.append((f'--{boundary}\r\nContent-Disposition: form-data; name="{file_field}"; '
                  f'filename="{filename}"\r\nContent-Type: {ctype}\r\n\r\n').encode())
    parts.append(content)
    parts.append(f"\r\n--{boundary}--\r\n".encode())
    return b"".join(parts), boundary


def parse_response(data):
    """Devuelve (canción | None, error | None). Ambos None = no hubo coincidencia."""
    if not isinstance(data, dict):
        return None, "Respuesta inesperada del servicio"
    if data.get("status") == "error":
        err = data.get("error") or {}
        code = err.get("error_code")
        if code in (900, 901):
            return None, "Se alcanzó el límite gratuito o el token no es válido."
        return None, err.get("error_message") or "Error del servicio"
    r = data.get("result")
    if not r:
        return None, None
    sp = ((r.get("spotify") or {}).get("external_urls") or {}).get("spotify")
    ap = (r.get("apple_music") or {}).get("url")
    return {
        "title": r.get("title") or "",
        "artist": r.get("artist") or "",
        "album": r.get("album") or "",
        "year": (r.get("release_date") or "")[:4],
        "song_link": r.get("song_link") or None,
        "spotify": sp or None,
        "apple": ap or None,
    }, None


def recognize(wav_bytes, token="", endpoint=None):
    body, boundary = build_multipart(
        {"api_token": token.strip() or "test", "return": "apple_music,spotify"},
        "file", "rec.wav", wav_bytes, "audio/wav")
    req = urllib.request.Request(endpoint or ENDPOINT, data=body, method="POST",
                                 headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    try:
        with urllib.request.urlopen(req, timeout=40) as r:
            raw = r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
    except urllib.error.URLError:
        return None, "Sin conexión a internet"
    except Exception as e:
        return None, f"No se pudo conectar: {str(e)[:80]}"
    try:
        return parse_response(json.loads(raw))
    except ValueError:
        return None, "Respuesta inesperada del servicio"


# ---------------------------------------------------------------------------
class RecognizeWindow:
    """Ventana 'Reconocer canción'. Se construye con tkinter solo cuando se usa."""

    def __init__(self, app, cfg):
        import tkinter as tk
        from tkinter import ttk
        from .theme import BG, FONT, FONT_B, GREEN, GREEN_DARK, MUTED, TEXT, button
        self.tk, self.ttk, self.app, self.cfg = tk, ttk, app, cfg
        self.cancel = threading.Event()
        self.win = tk.Toplevel(app)
        self.win.title("Reconocer canción — KonMusic")
        self.win.configure(bg=BG)
        self.win.geometry("460x430")
        self.win.resizable(False, False)
        self.win.transient(app)
        self.win.protocol("WM_DELETE_WINDOW", self.close)
        self._c = dict(BG=BG, FONT=FONT, FONT_B=FONT_B, GREEN=GREEN, GREEN_DARK=GREEN_DARK, MUTED=MUTED,
                       TEXT=TEXT)
        self._button = button
        self.title_lbl = tk.Label(self.win, text="", bg=BG, fg=GREEN_DARK, font=("Segoe UI", 15, "bold"),
                                  wraplength=420, justify="center")
        self.title_lbl.pack(pady=(18, 4))
        self.body_lbl = tk.Label(self.win, text="", bg=BG, fg=TEXT, font=FONT, wraplength=420, justify="center")
        self.body_lbl.pack(pady=4)
        self.bar = ttk.Progressbar(self.win, style="Leaf.Horizontal.TProgressbar", maximum=100, length=360)
        self.note = tk.Label(self.win, text="Se envía una grabación corta al servicio AudD para identificarla.",
                             bg=BG, fg=MUTED, font=("Segoe UI", 8), wraplength=420)
        self.btns = tk.Frame(self.win, bg=BG)
        self.btns.pack(side="bottom", fill="x", pady=14, padx=20)
        self.win.after(100, self.start)

    # -- utilidades de interfaz ---------------------------------------------------
    def _clear_buttons(self):
        for w in self.btns.winfo_children():
            w.destroy()

    def _add(self, text, cmd, kind="soft"):
        self._button(self.btns, text, cmd, kind).pack(fill="x", pady=3)

    def _alive(self):
        try:
            return bool(self.win.winfo_exists())
        except Exception:
            return False

    def close(self):
        self.cancel.set()
        if self._alive():
            self.win.destroy()

    # -- flujo -----------------------------------------------------------------------
    def start(self):
        if not self._alive():
            return
        self.cancel.clear()
        self._clear_buttons()
        self.title_lbl.config(text="🎤 Escuchando...")
        self.body_lbl.config(text="Acerca el micrófono a la música.")
        self.bar["value"] = 0
        self.bar.pack(pady=10)
        self.note.pack()
        self._add("Cancelar", self.close, "danger")
        threading.Thread(target=self._work, daemon=True).start()

    def _work(self):
        post = self.app.post
        try:
            pcm = record(SECONDS, lambda p: post(lambda: self._set_progress(p)), self.cancel)
        except Exception as e:
            msg = f"No se pudo usar el micrófono ({str(e)[:70]})."
            post(lambda: self._error(msg))
            return
        if pcm is None or self.cancel.is_set():
            return
        post(lambda: (self.title_lbl.config(text="Reconociendo..."), self.body_lbl.config(text="")))
        res, err = recognize(make_wav(pcm), self.cfg.get_setting("audd_token", ""))
        if self.cancel.is_set():
            return
        if err:
            post(lambda: self._error(err))
        elif res is None:
            post(self._not_found)
        else:
            post(lambda: self._found(res))

    def _set_progress(self, p):
        if self._alive():
            self.bar["value"] = p * 100

    def _finish_view(self):
        self.bar.pack_forget()
        self.note.pack_forget()
        self._clear_buttons()

    def _found(self, r):
        if not self._alive():
            return
        self._finish_view()
        self.title_lbl.config(text=r["title"] or "Canción encontrada")
        extra = " · ".join(x for x in (r["album"], r["year"]) if x)
        self.body_lbl.config(text="\n".join(x for x in (r["artist"], extra) if x))
        q = f'{r["artist"]} {r["title"]}'.strip()
        from .websearch import search_url
        self._add("Ver resultados en Google", lambda: webbrowser.open(search_url(q)), "primary")
        if r["spotify"]:
            self._add("Abrir en Spotify", lambda: webbrowser.open(r["spotify"]))
        if r["apple"]:
            self._add("Abrir en Apple Music", lambda: webbrowser.open(r["apple"]))
        if not r["spotify"] and not r["apple"] and r["song_link"]:
            self._add("Abrir enlaces de la canción", lambda: webbrowser.open(r["song_link"]))
        self._add("Copiar nombre", lambda: self._copy(q))
        self._add("Escuchar otra", self.start)

    def _copy(self, text):
        self.app.clipboard_clear()
        self.app.clipboard_append(text)

    def _not_found(self):
        if not self._alive():
            return
        self._finish_view()
        self.title_lbl.config(text="No la reconocí")
        self.body_lbl.config(text="No se encontró coincidencia. Acerca más el micrófono, sube el volumen "
                                  "e inténtalo otra vez.")
        self._add("Reintentar", self.start, "primary")
        self._add("Escribir el nombre en su lugar", self._type_instead)

    def _error(self, msg):
        if not self._alive():
            return
        self._finish_view()
        self.title_lbl.config(text="No se pudo reconocer")
        self.body_lbl.config(text=msg)
        self._add("Reintentar", self.start, "primary")
        self._add("Configurar token de AudD", self._token)
        self._add("Escribir el nombre en su lugar", self._type_instead)

    def _type_instead(self):
        from .websearch import ask_and_search
        self.close()
        ask_and_search(self.app)

    def _token(self):
        from tkinter import simpledialog
        t = simpledialog.askstring(
            "Token de AudD",
            "Sin token puedes reconocer unas pocas canciones por día.\n"
            "Con un token gratis (300 reconocimientos, sin tarjeta) se amplía.\n"
            "Créalo en dashboard.audd.io y pégalo aquí:",
            initialvalue=self.cfg.get_setting("audd_token", ""), parent=self.win)
        if t is not None:
            self.cfg.set_setting("audd_token", t.strip())
