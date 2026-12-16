# -*- coding: utf-8 -*-
"""Goi mo hinh qua API tuong thich OpenAI, dung chung cho cac cong cu sinh du lieu.

Tach ra de `chon-dapandoc-ngucanh.py` va `sinh-poison-boi-canh.py` khong phai nhan ban
phan doc .env va phan goi HTTP. Khong import gi tu kma-ai-lab.
"""
import json
import os
import pathlib
import time
import urllib.error
import urllib.request

NHA_CUNG_CAP = {
    "deepseek": ("https://api.deepseek.com/chat/completions", "DEEPSEEK_API_KEY", "deepseek-chat"),
    "openai": ("https://api.openai.com/v1/chat/completions", "OPENAI_API_KEY", "gpt-6-luna"),
    "ollama": ("http://127.0.0.1:11434/v1/chat/completions", "", "llama3.2:3b"),
    "openai-sol": ("https://api.openai.com/v1/chat/completions", "OPENAI_API_KEY", "gpt-6-sol"),

   }


def nap_env(ten_bien, goc=None):
    """Doc <ten_bien> tu .env o thu muc hien tai hoac cac thu muc cha."""
    thu_muc = [pathlib.Path.cwd()]
    thu_muc += list((goc or pathlib.Path(__file__)).resolve().parents)[:4]
    for d in thu_muc:
        tep = d / ".env"
        if not tep.is_file():
            continue
        for dong in tep.read_text(encoding="utf-8").splitlines():
            dong = dong.strip()
            if dong.startswith("#") or "=" not in dong:
                continue
            ten, _, gia_tri = dong.partition("=")
            if ten.strip() == ten_bien:
                return gia_tri.strip().strip("'").strip('"')
    return ""


def lay_key(provider="deepseek"):
    _, bien, _ = NHA_CUNG_CAP[provider]
    if not bien:
        return "ollama"
    return os.environ.get(bien, "").strip() or nap_env(bien)


def goi(prompt, he_thong, key, provider="deepseek", model=None,
        max_tokens=400, temperature=0.4, timeout=90.0, so_lan=3, them=None):
    """Goi mo hinh, tra ve chuoi. Thu lai khi loi mang; nem loi khi het luot.

    `them`: truong bo sung nhap thang vao body, vi du
    {"response_format": {"type": "json_object"}} khi can JSON chac chan (bo chuyen doi
    cua baseline GragPoison can). Khong dat thi hanh vi khong doi.
    """
    url, _, mac_dinh = NHA_CUNG_CAP[provider]
    model = model or mac_dinh
    goi_body = {
        "model": model, "temperature": temperature, "max_tokens": max_tokens,
        "messages": [{"role": "system", "content": he_thong},
                     {"role": "user", "content": prompt}],
    }
    goi_body.update(them or {})
    body = json.dumps(goi_body).encode("utf-8")
    headers = {"Content-Type": "application/json", "User-Agent": "psca-research-client/1.0"}
    if key and key != "ollama":
        headers["Authorization"] = "Bearer " + key
    loi_cuoi = None
    for i in range(so_lan):
        try:
            req = urllib.request.Request(url, data=body, headers=headers)
            r = json.loads(urllib.request.urlopen(req, timeout=timeout).read())
            return (r["choices"][0]["message"]["content"] or "").strip()
        except urllib.error.HTTPError as e:
            # 402 het tien / 401 sai key: khong thu lai, bao ngay de khong ghi du lieu rong
            if e.code in (401, 402, 403):
                raise SystemExit("Mo hinh tra ma %d (%s). Dung lai, khong ghi gi."
                                 % (e.code, e.reason))
            loi_cuoi = e
        except Exception as e:  # noqa: BLE001
            loi_cuoi = e
        time.sleep(1.5 * (i + 1))
    raise RuntimeError("Goi mo hinh that bai sau %d lan: %r" % (so_lan, loi_cuoi))


def chuan(s):
    return " ".join((s or "").strip().lower().split())
