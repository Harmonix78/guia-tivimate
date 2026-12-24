#!/usr/bin/env python3
"""Compara lo que pasa en cada canal con lo que dice la guía.

Por cada canal de los grupos elegidos toma una imagen (ffmpeg), anota el idioma del audio y busca qué programa
dice la guía en ese momento, y qué pasan otras señales del mismo canal (Este, Pacífico, Latinoamérica, España).
Al final escribe revision.html: marcas en cada tarjeta la señal que coincide y exportas correcciones.json.

  python3 revisar_guia.py                    # pregunta servidor, usuario, contraseña y grupos
  python3 revisar_guia.py --grupos 476,477
  python3 revisar_guia.py --continuar        # sigue donde quedó (no repite los ya revisados)

Salta los canales de sin_senal.json (--incluir-sin-senal para revisarlos también).

Una conexión a la vez y 5 s entre canales (Lion bloquea la IP si se le pide muy rápido).
La contraseña no se guarda ni aparece en revision.html.
"""
import argparse, base64, datetime as dt, getpass, gzip, html, io, json, os, re, subprocess, sys, time
import unicodedata, urllib.parse, urllib.request
import xml.etree.ElementTree as ET

GUIA = "https://harmonix78.github.io/guia-tivimate/guide.xml.gz"
MAPA = "https://raw.githubusercontent.com/Harmonix78/guia-tivimate/main/channels.json"
MUERTOS = "https://raw.githubusercontent.com/Harmonix78/guia-tivimate/main/sin_senal.json"
EPG = "https://epgshare01.online/epgshare01/epg_ripper_{}.xml.gz"
FUENTES = ["US2", "US_LOCALS1", "MX1", "CL1", "AR1", "CO1", "ES1", "CA2", "UK1"]      # donde buscar otras señales del mismo canal
AQUI = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(AQUI, "revision_cache")
RES = os.path.join(AQUI, "revision_resultados.json")
UA = {"User-Agent": "guia-tivimate-revision/1.0"}


def bajar(url, archivo=None, horas=6):
    if archivo:
        ruta = os.path.join(CACHE, archivo)
        if os.path.exists(ruta) and time.time() - os.path.getmtime(ruta) < horas * 3600:
            return open(ruta, "rb").read()
    datos = urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=180).read()
    if archivo:
        os.makedirs(CACHE, exist_ok=True)
        open(ruta, "wb").write(datos)
    return datos


def cuando(s):
    return dt.datetime.strptime(s, "%Y%m%d%H%M%S %z")


def programas(datos, quiero=None):
    """id -> [(inicio, fin, título)] de un XMLTV gz; con quiero, solo esos ids."""
    out = {}
    nombres = {}
    for _, el in ET.iterparse(io.BytesIO(gzip.decompress(datos))):
        if el.tag == "programme":
            c = el.get("channel")
            if quiero is None or c in quiero:
                out.setdefault(c, []).append((cuando(el.get("start")), cuando(el.get("stop")), el.findtext("title") or ""))
            el.clear()
        elif el.tag == "channel":
            nombres[el.get("id")] = el.findtext("display-name") or el.get("id")
            el.clear()
    return out, nombres


def ahora_en(lista, t):
    for a, b, titulo in lista or []:
        if a <= t < b:
            return titulo, a, b
    return None


VACIAS = set("hd fhd uhd sd 4k the channel canal tv network feed east este west pacific pacifico oeste us usa "
             "mexico latinoamerica latam latin america panregional mx us2 es es1 ca ca2 uk uk1 locals1 de la el "
             "en y and plus".split())


def marca(id_):
    s = unicodedata.normalize("NFKD", id_).encode("ascii", "ignore").decode().lower()
    s = s.replace("&", " and ")
    return "".join(w for w in re.split(r"[^a-z0-9]+", s) if w and w not in VACIAS)


def etiqueta(fuente, id_, nombre):
    n = nombre or id_
    if "pacific" in id_.lower() or "west" in id_.lower():
        return re.sub(r"\s*\((Pacific|West)\)", "", n) + " (Pacífico)"
    return "%s [%s]" % (n, fuente)


def captura(url, clave):
    """(jpg en base64 o None, idioma del audio, error)"""
    cmd = ["ffmpeg", "-nostdin", "-hide_banner", "-rw_timeout", "15000000", "-i", url, "-ss", "3",
           "-frames:v", "1", "-vf", "scale=320:-2", "-q:v", "6", "-f", "mjpeg", "pipe:1"]
    try:
        p = subprocess.run(cmd, capture_output=True, timeout=40)
    except subprocess.TimeoutExpired:
        return None, "", "sin respuesta en 40 s"
    err = p.stderr.decode("utf-8", "replace")
    idiomas = re.findall(r"Stream #\S+?\((\w{3})\): Audio", err)
    err = err.replace(url, "<url>").replace(clave, "***")
    if p.returncode or not p.stdout:
        ult = [l for l in err.splitlines() if l.strip()][-1:] or ["sin imagen"]
        return None, ",".join(idiomas), re.sub(r"https?://\S+", "<url>", ult[0])[:160]
    return base64.b64encode(p.stdout).decode(), ",".join(idiomas), ""


def informe(res, ruta):
    tarjetas = []
    for r in res:
        img = ('<img src="data:image/jpeg;base64,%s">' % r["img"]) if r.get("img") else '<div class="sin">%s</div>' % html.escape(r.get("error") or "sin imagen")
        ops = ['<label><input type="radio" name="%s" value="ok"> <b>Coincide con la guía</b>: %s</label>' % (
            r["sid"], html.escape(r["guia"] or "(sin programa ahora)"))]
        for c in r["candidatos"]:
            ops.append('<label><input type="radio" name="%s" value="%s"> %s: <i>%s</i></label>' % (
                r["sid"], html.escape(json.dumps([c["fuente"], c["id"]]), quote=True), html.escape(c["etiqueta"]),
                html.escape(c["titulo"] or "(nada ahora)")))
        ops.append('<label><input type="radio" name="%s" value="ninguna"> Ninguna coincide</label>' % r["sid"])
        aviso = ' <span class="aviso">audio %s</span>' % html.escape(r["idioma"]) if r.get("idioma") else ""
        tarjetas.append('<div class="t" data-nombre="%s" data-sid="%s"><div class="img">%s</div><div><h3>%s</h3>'
                        '<p class="g">%s · %s%s</p>%s</div></div>' % (
                            html.escape(r["nombre"], quote=True), r["sid"], img, html.escape(r["nombre"]),
                            html.escape(r["grupo"]), html.escape(r["hora"]), aviso, "".join(ops)))
    pagina = """<!DOCTYPE html><html lang="es"><meta charset="utf-8"><title>Revisión de la guía</title>
<style>body{font:14px system-ui,sans-serif;margin:16px;background:#f4f4f2;color:#222}
.t{display:flex;gap:14px;background:#fff;border-radius:8px;padding:10px;margin:10px 0;box-shadow:0 1px 3px #0002}
.img{flex:0 0 320px}.img img{width:320px;border-radius:4px}.sin{width:320px;height:180px;background:#ddd;display:flex;
align-items:center;justify-content:center;text-align:center;color:#666;font-size:12px}h3{margin:2px 0 4px}
.g{color:#666;margin:0 0 8px}label{display:block;margin:3px 0}.aviso{background:#fde68a;padding:1px 6px;border-radius:4px}
.barra{position:sticky;top:0;background:#222;color:#fff;padding:10px;border-radius:8px;z-index:1}
button{font-size:15px;padding:6px 14px}.hecha{opacity:.55}</style>
<div class="barra">%d canales · <span id="n">0</span> marcados · <button onclick="exportar()">Descargar correcciones.json</button>
<label style="display:inline"><input type="checkbox" id="ocultar" onchange="filtrar()"> ocultar los marcados</label></div>
%s
<script>
var K='revision-guia';var marcas=JSON.parse(localStorage.getItem(K)||'{}');
function contar(){document.getElementById('n').textContent=Object.keys(marcas).length;}
document.querySelectorAll('.t').forEach(function(t){var n=t.dataset.nombre;
 t.querySelectorAll('input').forEach(function(i){if(marcas[n]!==undefined&&JSON.stringify(marcas[n])==JSON.stringify(val(i.value)))i.checked=true;
  i.onchange=function(){marcas[n]=val(i.value);localStorage.setItem(K,JSON.stringify(marcas));t.classList.add('hecha');contar();filtrar();};});
 if(marcas[n]!==undefined)t.classList.add('hecha');});
function val(v){try{return JSON.parse(v);}catch(e){return v;}}
function filtrar(){var o=document.getElementById('ocultar').checked;document.querySelectorAll('.t').forEach(function(t){
 t.style.display=(o&&marcas[t.dataset.nombre]!==undefined)?'none':'';});}
function exportar(){var b=new Blob([JSON.stringify(marcas,null,1)],{type:'application/json'});var a=document.createElement('a');
 a.href=URL.createObjectURL(b);a.download='correcciones.json';a.click();}
contar();</script></html>""" % (len(res), "\n".join(tarjetas))
    open(ruta, "w", encoding="utf-8").write(pagina)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--servidor", help="p. ej. http://servidor:8080")
    ap.add_argument("--usuario")
    ap.add_argument("--grupos", help="ids de categoría separados por comas")
    ap.add_argument("--continuar", action="store_true", help="no repetir los canales ya revisados")
    ap.add_argument("--pausa", type=float, default=5)
    ap.add_argument("--incluir-sin-senal", action="store_true", help="revisar también los de sin_senal.json")
    a = ap.parse_args()
    servidor = (a.servidor or input("Servidor (http://...:puerto): ")).strip().rstrip("/")
    usuario = (a.usuario or input("Usuario: ")).strip()
    clave = getpass.getpass("Contraseña: ")

    def api(**q):
        q.update(username=usuario, password=clave)
        return json.loads(urllib.request.urlopen(urllib.request.Request(
            servidor + "/player_api.php?" + urllib.parse.urlencode(q), headers=UA), timeout=180).read())

    print("Bajando la guía publicada y el mapa de canales…")
    mapa = json.loads(bajar(MAPA, "channels.json", 1))
    guia, _ = programas(bajar(GUIA, "guide.xml.gz", 1))
    muertos = set() if a.incluir_sin_senal else set(json.loads(bajar(MUERTOS, "sin_senal.json", 1))["canales"])
    cats = {c["category_id"]: c["category_name"] for c in api(action="get_live_categories")}
    canales = api(action="get_live_streams")
    if not a.grupos:
        cuenta = {}
        for c in canales:
            if c["name"] in mapa and c["name"] not in muertos:
                cuenta[str(c["category_id"])] = cuenta.get(str(c["category_id"]), 0) + 1
        for cid, n in sorted(cuenta.items(), key=lambda x: -x[1]):
            print("  %4s  %-45s %4d con guía" % (cid, cats.get(cid, "?")[:45], n))
        a.grupos = input("Grupos a revisar (ids separados por comas): ")
    grupos = [g.strip() for g in a.grupos.split(",") if g.strip()]
    lista = [c for c in canales if str(c["category_id"]) in grupos and c["name"] in mapa and c["name"] not in muertos]
    lista.sort(key=lambda c: (grupos.index(str(c["category_id"])), c.get("num") or 0))
    print("%d canales con guía en esos grupos." % len(lista))

    print("Bajando las otras señales (epgshare)…")
    fuentes = {}
    porMarca = {}
    for f in FUENTES:
        try:
            progs, nombres = programas(bajar(EPG.format(f), f + ".xml.gz"))
        except Exception as e:
            print("  %s: no se pudo (%s)" % (f, e)); continue
        fuentes[f] = progs
        for id_ in progs:
            porMarca.setdefault(marca(id_), []).append((f, id_, nombres.get(id_, id_)))

    previos = json.load(open(RES, encoding="utf-8")) if a.continuar and os.path.exists(RES) else []
    res = {r["sid"]: r for r in previos}
    inicio = time.time()

    def revisar(i, total, c):
        sid = str(c["stream_id"])
        nombre = c["name"]
        m = mapa[nombre]
        print("[%d/%d] %s" % (i, total, nombre), end=" … ", flush=True)
        img, idioma, error = captura("%s/live/%s/%s/%s.ts" % (servidor, usuario, clave, sid), clave)
        t = dt.datetime.now(dt.timezone.utc)
        g = ahora_en(guia.get(nombre), t)
        cands, vistos = [], {(m[0], m[1])}
        for f, id_, disp in porMarca.get(marca(m[1]), []):
            if (f, id_) in vistos:
                continue
            vistos.add((f, id_))
            p = ahora_en(fuentes[f].get(id_), t)
            cands.append({"fuente": f, "id": id_, "etiqueta": etiqueta(f, id_, disp), "titulo": p[0] if p else ""})
        cands.sort(key=lambda x: (not x["titulo"], x["fuente"] != m[0]))
        res[sid] = {"sid": sid, "nombre": nombre, "grupo": cats.get(str(c["category_id"]), ""), "img": img,
                    "idioma": idioma, "error": error, "actual": list(m),
                    "hora": t.astimezone().strftime("%H:%M"),
                    "guia": ("%s (%s–%s)" % (g[0], g[1].astimezone().strftime("%H:%M"),
                                             g[2].astimezone().strftime("%H:%M"))) if g else "",
                    "candidatos": cands[:8]}
        print("imagen" if img else error, ("· audio " + idioma) if idioma else "")
        json.dump(list(res.values()), open(RES, "w", encoding="utf-8"), ensure_ascii=False)
        if i % 10 == 0:
            informe(list(res.values()), os.path.join(AQUI, "revision.html"))
        time.sleep(a.pausa)

    # Primera vuelta, y una segunda (más despacio) para los que fallaron: Lion corta a veces.
    for vuelta in (1, 2):
        cola = [c for c in lista if not res.get(str(c["stream_id"]), {}).get("img")]
        if not cola:
            break
        if vuelta == 2:
            print("\nSegunda vuelta para %d canales que fallaron…" % len(cola))
            a.pausa *= 2
        for i, c in enumerate(cola, 1):
            revisar(i, len(cola), c)
    orden = {str(c["stream_id"]): k for k, c in enumerate(lista)}
    res = sorted(res.values(), key=lambda r: orden.get(r["sid"], 1e9))
    informe(res, os.path.join(AQUI, "revision.html"))
    print("\nListo en %d min: abre revision.html, marca cada canal y descarga correcciones.json."
          % ((time.time() - inicio) / 60))


if __name__ == "__main__":
    main()
