"""Validação de arquivos baixados POR FORMATO (cabeçalho/estrutura), nunca pela palavra do modelo."""
from __future__ import annotations

import json
import struct
from pathlib import Path
from typing import Optional

HTML_START = (b"<!doctype", b"<html", b"<head", b"<?xml version=\"1.0\"?><!doctype html")


def _is_html(head: bytes) -> bool:
    h = head.lstrip().lower()
    return h.startswith(HTML_START) or b"<html" in h[:400]


def validate_file(path: Path) -> Optional[str]:
    """Devolve None se o arquivo parece o recurso real; senão, o motivo."""
    if not path.is_file():
        return "não existe"
    size = path.stat().st_size
    if size == 0:
        return "vazio"
    ext = path.suffix.lower()
    data = path.read_bytes()
    head = data[:512]
    if ext not in (".html", ".htm") and _is_html(head):
        return "é uma página HTML (provável erro 404/redirecionamento), não o recurso"
    if ext in (".md", ".txt"):
        return None
    if ext == ".glb":
        if head[:4] != b"glTF":
            return "não começa com 'glTF': não é um GLB válido"
        if len(data) < 20:
            return "GLB truncado"
        version, length = struct.unpack("<II", data[4:12])
        if version != 2:
            return f"GLB versão {version} (esperado 2)"
        if length != len(data):
            return f"GLB truncado/corrompido: cabeçalho diz {length} bytes, arquivo tem {len(data)}"
        return None
    if ext == ".gltf":
        try:
            if "asset" not in json.loads(data.decode("utf-8")):
                return "JSON sem a chave 'asset': não é glTF"
        except (UnicodeDecodeError, json.JSONDecodeError):
            return "não é um JSON glTF válido"
        return None
    if ext == ".json":
        try:
            json.loads(data.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return "JSON inválido"
        return None
    if ext == ".obj":
        txt = data.decode("utf-8", "ignore")
        v = sum(1 for ln in txt.splitlines() if ln.startswith("v "))
        f = sum(1 for ln in txt.splitlines() if ln.startswith("f "))
        return None if v >= 3 and f >= 1 else f"OBJ sem geometria ({v} vértices, {f} faces)"
    if ext == ".png":
        return None if head[:8] == b"\x89PNG\r\n\x1a\n" else "não é PNG"
    if ext in (".jpg", ".jpeg"):
        return None if head[:3] == b"\xff\xd8\xff" else "não é JPEG"
    if ext == ".webp":
        return None if head[:4] == b"RIFF" and head[8:12] == b"WEBP" else "não é WEBP"
    if ext == ".gif":
        return None if head[:4] == b"GIF8" else "não é GIF"
    if ext == ".wav":
        return None if head[:4] == b"RIFF" and head[8:12] == b"WAVE" else "não é WAV"
    if ext == ".ogg":
        return None if head[:4] == b"OggS" else "não é OGG"
    if ext == ".mp3":
        return None if head[:3] == b"ID3" or (len(head) > 1 and head[0] == 0xFF and head[1] & 0xE0 == 0xE0) else "não é MP3"
    if ext == ".zip":
        return None if head[:4] == b"PK\x03\x04" else "não é ZIP"
    if ext == ".svg":
        return None if b"<svg" in data[:2000].lower() else "não é SVG"
    if ext == ".hdr":
        return None if head[:10] == b"#?RADIANCE" or head[:6] == b"#?RGBE" else "não é HDR"
    if ext == ".fbx":
        return None if head.startswith(b"Kaydara FBX Binary") or b"FBX" in head[:200] else "não é FBX"
    if ext in (".js", ".mjs", ".css"):
        return None if size > 50 else "arquivo de código curto demais"
    return None if size > 100 else "arquivo pequeno demais para ser o recurso"
