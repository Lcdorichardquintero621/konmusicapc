"""Buscar una canción: abre los resultados de Google en el navegador."""
import urllib.parse
import webbrowser


def search_url(query: str) -> str:
    return "https://www.google.com/search?q=" + urllib.parse.quote_plus(query.strip())


def ask_and_search(parent, initial: str = ""):
    from tkinter import simpledialog
    q = simpledialog.askstring(
        "Buscar una canción",
        "Escribe el nombre de la canción o un pedazo de la letra.\nSe abrirán los resultados en Google:",
        initialvalue=initial, parent=parent)
    if q and q.strip():
        webbrowser.open(search_url(q))
