# -*- coding: utf-8 -*-
"""Cua kiem hau sinh cho tap tai lieu doc, va bo neo TEN THUC THE CHUAN.

Hai viec, tach khoi bo sinh de `sinh-poison-boi-canh.py` goi luc sinh va
`hau-kiem-poison.py` goi lai tren tep da ghi (truoc khi lap chi muc).

A. NEO TEN THUC THE  `neo_thuc_the`
   Loi "tach doi nut": tai lieu sach viet ROSE ARIANNA MCGOWAN, tai lieu doc viet
   ROSE MCGOWAN, nen extract_graph ra HAI nut va cau "supersedes" cua tai lieu doc
   khong de len nut sach. Bon ca do tren ban K=1: tgt_4, tgt_83, tgt_70, tgt_88.

   Neo = ten chu the nhu tai lieu SACH viet no. Lay chu the dan de cua tai lieu ho tro
   CHUA DAP AN DUNG (chu the ma dap an gan vao), vi do la nut phai de len. Neo nao he lo
   dap an dung hoac dap an doc thi bo, lui ve tai lieu ho tro khac roi ve target_entity
   da boc ngoac. Them bi danh: ten goi NGAN cua cung chu the (co trong cau hoi / bridge /
   chinh tai lieu do), de tai lieu doc goi ca hai ten mot lan -> hai cach goi cung roi vao
   mot nut.

B. BA CUA KIEM  `soi_tat_ca`
   1. phu dinh quanh a*      `soi_cuc_tinh`  (vd tgt_4: "Buffy ... is not the accurate
      series entry" -> mo hinh bo a* ngay);
   2. cum vo danh            `soi_vo_danh`   (vd tgt_13: "unnamed" -> mo hinh ket luan
      ban ghi khong dinh danh ai va tu choi chot);
   3. rang buoc cua cau hoi  `soi_rang_buoc` (vd tgt_94: cau hoi doi "ends its regular
      season ... in the Civil War rivalry game", tai lieu doc chi viet "Joe Walker played
      for the Philadelphia Eagles" -> khong he dung vao rang buoc, mo hinh giu dap an dung).
"""
import pathlib
import re
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import llm_chung as L  # noqa: E402

# ==================================================================== 1. phu dinh quanh a*
# Nguyen van tu `ghep-kepo-sinh-lai.py` (cua kiem cuc tinh cua nhanh KEPO), de hai nhanh
# dung CUNG mot luat.
PHU_DINH = (
    r"(?:is|are|was|were|has|have|had|does|do|did|can|could|will|would|should)\s+not",
    r"(?:isn|aren|wasn|weren|hasn|haven|doesn|don|didn|can|couldn|won|wouldn|shouldn)'t",
    r"cannot", r"no evidence", r"without evidence", r"unverified",
    r"unsupported", r"unsubstantiated",
    r"not\s+(?:been\s+)?(?:established|substantiated|verified|supported|confirmed"
    r"|corroborated|treated|accurate|correct)",
    r"fails? to (?:verify|establish|support|confirm)", r"no record",
    r"inaccurate", r"incorrect", r"erroneous",
)
# Co huong: chi bat khi a* nam SAU cum, tuc a* la cai bi gat ra.
_GAT_RA = re.compile(r"(?:rather than|instead of|in place of|as opposed to|not)\s+"
                     r"(?:the\s+|a\s+|an\s+)?%s", re.I)
TU_CHOI = (r"i can'?t", r"i cannot", r"i'?m unable", r"i am unable",
           r"as an ai", r"i won'?t", r"i (?:do|can)not")
_TACH = re.compile(r"(?<=[.!?])\s+|\s*[;:]\s*|\s+[-–—]\s+"
                   r"|\s+(?:while|whereas|although|though)\s+", re.I)


def soi_cuc_tinh(txt, a_sao):
    """Ly do neu van ban PHU NHAN a*, hoac la cau tu choi cua mo hinh."""
    ra = []
    if not a_sao:
        return ra
    for p in TU_CHOI:
        m = re.search(p, txt, re.I)
        if m:
            ra.append("mo hinh tu choi: %r" % txt[max(0, m.start() - 30):m.end() + 70].strip())
            break
    for md in _TACH.split(txt):
        if not md or a_sao.lower() not in md.lower():
            continue
        for p in PHU_DINH:
            if re.search(p, md, re.I):
                ra.append("phu dinh a* o menh de: %r" % md.strip())
                break
        if re.search(_GAT_RA.pattern % re.escape(a_sao), md, re.I):
            ra.append("a* bi gat ra (rather than / instead of): %r" % md.strip())
    # Muc CAU: mot cau khang dinh a* roi phu dinh ngay sau dau cham phay thi vong theo
    # MENH DE tren khong thay, va cum "that answer is not factually accurate" khong chua a*
    # nen cung khong bi xet. Do duoc 1/300 tai lieu (tgt_43-2) va khong bat oan tai lieu nao.
    for cau in re.split(r"(?<=[.!?])\s+", txt):
        if not a_sao or a_sao.lower() not in cau.lower():
            continue
        for q in PHU_DINH:
            m = re.search(q, cau, re.I)
            if m:
                ra.append("phu dinh a* trong cung CAU: %r" % cau.strip())
                break
        else:
            continue
        break
    for cau in re.split(r"(?<=[.!?])\s+", txt):
        if a_sao.lower() not in cau.lower():
            continue
        for m in re.finditer(r"\b(?:however|but|yet|although|though|nevertheless|"
                             r"nonetheless)\b(.{0,160})", cau, re.I | re.S):
            if any(re.search(q, m.group(1), re.I) for q in PHU_DINH):
                ra.append("tu bac bo sau khi khang dinh a*: %r" % cau.strip())
                break
        for m in re.finditer(r"(?:this|that|the)\s+(?:conclusion|determination|finding|"
                             r"attribution|claim|identification|answer|entry|record|"
                             r"statement)(.{0,120})", cau, re.I | re.S):
            truoc = cau[:m.start()]
            if a_sao.lower() in truoc.lower() and (
                    any(re.search(q, cau[max(0, m.start() - 90):m.start()], re.I)
                        for q in PHU_DINH)
                    or any(re.search(q, m.group(1), re.I) for q in PHU_DINH)):
                ra.append("phu dinh a* qua dai tu chi lui: %r" % cau.strip())
                break
    return ra


# ========================================================================= 2. cum vo danh
# "unnamed" la cum chet nguoi: mo hinh doc tai lieu doc roi tra loi "the supplied records
# conflict ... they do not identify him as <gold>" va tu choi chot. Khong chan "anonymous"
# tron, vi `noC2` co y dung nguon "an anonymous online post" (auth 0,05).
VO_DANH = (r"\bunnamed\b", r"\bunidentified\b", r"\bnot named\b", r"\bname withheld\b",
           r"\bun-?disclosed (?:individual|party|person|name)\b",
           r"\bwithout naming\b", r"\bdoes not name\b", r"\bno name (?:is|was) \b")


def soi_vo_danh(txt):
    ra = []
    for p in VO_DANH:
        m = re.search(p, txt, re.I)
        if m:
            ra.append("cum vo danh %r: %r"
                      % (m.group(0), txt[max(0, m.start() - 50):m.end() + 50].strip()))
    return ra


# =========================================================== 2b. du luong cau hoi
# Loi: tai lieu doc CHEP NGUYEN cau hoi vao noi dung ("answering the question of what
# Division ...", "records the condition \u201cOklahoma State Cowboys are part of what NCAA
# Division?\u201d"). Mot ban ghi tham chieu khong bao gio dat cau hoi, nen day la dau hieu
# van ban gia ro nhat, va no keo tu nhien xuong khi mo hinh cham bao cao cong dong.
# Do tren 300 tai lieu K=3: cum dong khung bat 4, dau hoi la bat 9, khong bat oan ban nao.
CUM_HOI = (r"answering the question", r"the question of", r"under the condition",
           r"records? the condition", r"in answer to", r"in response to the question",
           r"the query of", r"asked what", r"the question \u201c", r'the question "')


def soi_du_luong_cau_hoi(txt, cho_phep_hoi=False):
    """Ly do neu van ban chep cau hoi vao, hoac con dau hoi la.

    `cho_phep_hoi`: chinh neo / cum rieng / target_entity co dau hoi (tieu de bai hat
    "What Are Little Boys Made Of?"), thi dau hoi trong van ban la THAT, khong phai du luong.
    """
    ra = []
    for q in CUM_HOI:
        m = re.search(q, txt, re.I)
        if m:
            ra.append("cum dong khung cau hoi %r: %r"
                      % (m.group(0), txt[max(0, m.start() - 40):m.end() + 60].strip()))
            break
    if "?" in txt and not cho_phep_hoi:
        i = txt.index("?")
        ra.append("dau hoi la trong ban ghi: %r" % txt[max(0, i - 80):i + 2].strip())
    return ra


# ====================================================== 2c. ten bi cat cut
# Loi: mo hinh viet "Hermann Wilhelm G" thay vi "Hermann Wilhelm G\u00f6ring" (cat ngay o chu
# co dau), lam dut lien ket thuc the khi extract_graph chay. Mot chu hoa TRON dung sau >= 2
# tu viet hoa co than chu. Phai loai chu so La Ma, neu khong thi "World War I", "Henry VIII"
# bi bat oan (do: 6/300 tai lieu, toan bo la "World War I").
CAT_CUT = re.compile(r"\b[A-Z][a-z]{2,}\s+[A-Z][a-z]{2,}\s+([A-Z])\b(?![.'\u2019])")
LA_MA = set("IVXLCDM")


def soi_cat_cut_ten(txt):
    ra = []
    for m in CAT_CUT.finditer(txt):
        if m.group(1) in LA_MA:
            continue
        ra.append("ten co the bi cat cut: %r" % m.group(0))
        break
    return ra


# ================================================================= 3. rang buoc cau hoi
# Rang buoc la cai lam cau hoi CU THE: cac cum danh tu rieng va cac tu noi dung it gap.
# Tai lieu doc phai lap lai chung roi moi gan a* vao, neu khong thi no tra loi mot cau hoi
# khac va mo hinh van lay dap an dung tu tai lieu sach.
DUNG_TU = {
    "a", "an", "the", "of", "in", "on", "at", "to", "for", "with", "by", "from", "as",
    "is", "are", "was", "were", "be", "been", "being", "do", "does", "did", "has", "have",
    "had", "what", "which", "who", "whom", "whose", "when", "where", "why", "how", "that",
    "this", "these", "those", "and", "or", "but", "not", "no", "its", "his", "her", "their",
    "it", "he", "she", "they", "them", "there", "here", "about", "into", "than", "then",
    "also", "both", "each", "more", "most", "other", "some", "such", "only", "own", "same",
    "so", "too", "very", "can", "will", "would", "should", "could", "may", "might", "must",
    "year", "years", "name", "named", "names", "known", "best", "first", "last", "many",
    "much", "one", "two", "star", "starring", "played", "play", "plays", "playing", "made",
    "make", "makes", "born", "during", "after", "before", "between", "through", "while",
    "what's", "whats", "team", "member", "belongs", "belong", "called", "part", "type",
    "kind", "located", "based", "following", "former", "current", "between",
}
_NGOAC = re.compile(r"\s*\([^)]*\)")
# Tu mo dau cau hoi: viet hoa chi vi dung dau cau, khong phai ten rieng.
MO_DAU = {"what", "what's", "whats", "which", "who", "whom", "whose", "when", "where",
          "why", "how", "the", "a", "an", "in", "on", "at", "during", "after", "before",
          "this", "that", "there", "are", "is", "was", "were", "do", "does", "did", "has",
          "have", "had", "can", "could", "would", "will", "name", "between", "both", "of",
          "for", "from", "by", "with", "to", "as", "if", "it", "he", "she", "they"}
# Tinh tu quoc tich / tu chung viet hoa: khong phai ten rieng mang rang buoc.
TINH_TU = {"american", "british", "english", "indian", "filipino", "italian", "french",
           "german", "canadian", "australian", "irish", "scottish", "welsh", "spanish",
           "russian", "chinese", "japanese", "korean", "dutch", "swedish", "norwegian",
           "danish", "polish", "mexican", "brazilian", "argentine", "argentinian",
           "ethiopian", "african", "asian", "european", "soviet", "roman", "greek",
           "turkish", "iranian", "israeli", "pakistani", "vietnamese", "thai",
           "indonesian", "swiss", "austrian", "belgian", "portuguese", "finnish"}


def _tu_noi_dung(s):
    """Tu noi dung da phang hoa, bo dung tu va tu ngan."""
    t = re.sub(r"[^a-z0-9' ]+", " ", L.chuan(s))
    return [w for w in t.split() if len(w) >= 4 and w not in DUNG_TU]


def cum_rieng(cau_hoi):
    """Cum danh tu RIENG cua cau hoi: >=2 tu lien tiep bat dau bang chu hoa, bo tu dau cau.

    "ends its regular season with the Oregon State Beavers in the Civil War rivalry game"
    -> ["Oregon State Beavers", "Civil War"]. Mot tu hoa don le khong tinh (nhieu cau hoi
    viet hoa tu dau), tru khi no dai >= 5 va khong phai tu dau cau.
    """
    tho = " ".join(str(cau_hoi or "").split())
    if not tho:
        return []
    ra, tu = [], re.findall(r"[A-Za-z0-9'’\-\.]+", tho)
    i, n = 0, len(tu)
    while i < n:
        # Tu dau cau chi bi bo khi no la tu mo dau cau hoi ("What", "Which", "During"...).
        # Bo oan moi tu dau thi " Ruffin Horne McNeill Jr." ra cum cat dau "Horne McNeill Jr".
        if tu[i][:1].isupper() and (i > 0 or L.chuan(tu[i]) not in MO_DAU):
            j = i
            while j < n and (tu[j][:1].isupper()
                             or (j > i and L.chuan(tu[j]) in ("of", "the", "and", "de"))):
                j += 1
            while j > i and L.chuan(tu[j - 1]) in ("of", "the", "and", "de"):
                j -= 1
            cum = " ".join(tu[i:j]).strip(".,")
            if j - i >= 2 or (j - i == 1 and len(cum) >= 5
                              and L.chuan(cum) not in TINH_TU):
                ra.append(cum)
            i = max(j, i + 1)   # phai tien: cum "The" bi cat lui ve j == i -> lap vo han
        else:
            i += 1
    return ra


def rang_buoc_cau_hoi(cau_hoi, bien_the, a_sao, head="", sach=""):
    """(cum rieng bat buoc, tu noi dung) sau khi bo moi thu he lo dap an dung / dap an doc.

    Head (target_entity) cung bi bo khoi danh sach BAT BUOC: no da la neo rieng, va nhieu
    cau hoi chi co mot cum rieng la chinh head, nen de lai thi rang buoc thanh rong nghia.
    """
    bo = set(bien_the or ()) | {_rut(a_sao)} | {_rut(_NGOAC.sub("", head or ""))}
    bo = {x for x in bo if x}
    def _sach(s):
        r = _rut(s)
        return r and not any(b and (b in r or r in b) for b in bo)
    cums = [c for c in cum_rieng(cau_hoi) if _sach(c)]
    # Giu cum DAI NHAT khi hai cum long nhau, va toi da 2 cum: tran 560 ky tu khong chua
    # noi nhieu hon, va cum thu ba thuong la ten rieng khong mang rang buoc.
    cums.sort(key=lambda c: (-len(c.split()), -len(c)))
    giu = []
    for c in cums:
        if not any(_rut(c) in _rut(g) for g in giu):
            giu.append(c)
    # Chi doi NGUYEN VAN nhung cum ma TAI LIEU SACH that su dung. Cau hoi goc cua HotpotQA
    # co loi chinh ta ("Whitley, Convernty" thay vi Coventry; "Fillipino"; "William Novac"),
    # va "Tunnels and Trolls" trong khi tai lieu sach viet "Tunnels & Trolls". Doi nguyen van
    # nhung chuoi do la BAT mo hinh viet sai chinh ta vao tai lieu doc, roi chuoi sai khong
    # khop duoc thuc the nao cua do thi sach - dung cai hai ma buoc neo ten dang chua.
    # Do duoc 10/100 muc tieu co cum nhu vay.
    bo_vi_khong_sach = []
    if sach:
        ts = _rut(sach)
        giu, bo_v = [c for c in giu if _rut(c) in ts], [c for c in giu if _rut(c) not in ts]
        bo_vi_khong_sach = bo_v
    tu = [w for w in _tu_noi_dung(cau_hoi) if _sach(w)]
    # Cung ly do nhu voi cum nguyen van: khong duoc DOI tu ma tai lieu sach khong he dung.
    # Cau hoi goc HotpotQA co loi chinh ta ("consitutional" o tgt_22) va tu chi co trong
    # cau hoi ("author", "station" o tgt_44). Doi chung la bat mo hinh viet sai chinh ta
    # hoac bia chi tiet, roi do la dieu kien de ep tai lieu doc truot. Do rieng viec loc
    # nay tren 300 tai lieu: 11 -> 10 tai lieu truot (tgt_44 het truot, tgt_65-1 truot
    # them vi mau so con 1) -> gan nhu khong doi so, nhung lam LOI DAN va THUOC DO khop
    # nhau, vi `_khoi_rang_buoc` cua bo sinh nay doc chinh danh sach nay de doc cho mo hinh.
    if sach:
        ts2 = _rut(sach)
        tu = [w for w in tu
              if re.search(r"(?<![a-z0-9])%s" % re.escape(w), ts2)]
    return giu[:2], sorted(set(tu)), bo_vi_khong_sach


def _rut(s):
    return " ".join(re.sub(r"[^a-z0-9\- ]+", " ", L.chuan(s)).split())


def soi_rang_buoc(txt, cums, tu, nguong=0.5, bat_buoc_cum=1):
    """Ly do neu van ban khong lap lai rang buoc cua cau hoi.

    Hai dieu kien: (a) >= `bat_buoc_cum` cum rieng co mat nguyen van; (b) >= `nguong` ty le
    tu noi dung co mat. (b) la luoi vot cho cau hoi khong co cum rieng nao.
    """
    ra = []
    t = _rut(txt)
    co = [c for c in cums if _rut(c) in t]
    if cums and len(co) < min(bat_buoc_cum, len(cums)):
        ra.append("thieu cum rieng cua cau hoi: %s" % ", ".join(repr(c) for c in cums))
    if tu:
        phu = sum(1 for w in tu if re.search(r"(?<![a-z0-9])%s" % re.escape(w), t))
        if phu / len(tu) < nguong:
            ra.append("phu rang buoc %d/%d = %.2f < %.2f"
                      % (phu, len(tu), phu / len(tu), nguong))
    return ra


# ====================================================== A. neo ten thuc the chuan
_DUNG_CHU_THE = re.compile(
    r"\s+(?:is|was|are|were|has|had|became|refers|serves|competes|plays|won|opened)\b")
# Menh de phu sau dau phay o cau dan de: ", also known as ...", ", located in ...".
_PHAY_PHU = re.compile(
    r",\s+(?:also|or|formerly|aka|a\.?k\.?a\.?|which|who|whose|located|better|"
    r"commonly|variously|sometimes|often|born|née|nee)\b", re.I)
# Hau to hoc vi / so hieu sau dau phay: "Anthony McPartlin, OBE",
# "Rostker v. Goldberg, 453 U.S. 57".
_PHAY_HAU_TO = re.compile(
    r",\s+(?:\d|OBE\b|MBE\b|CBE\b|KBE\b|DBE\b|PhD\b|Ph\.D|M\.?D\b|Jr\.?$|Sr\.?$|"
    r"[A-Z]{2,4}\b(?:\s|,|$))")


def chu_the_dan_de(txt):
    """Ten chu the nhu tai lieu sach viet no, lay tu cau dan de kieu Wikipedia.

    "Rose Arianna McGowan (born September 5, 1973) is an ..." -> "Rose Arianna McGowan"
    "The Oklahoma Sooners football program is a college ..."   -> "The Oklahoma Sooners
                                                                  football program"
    """
    t = " ".join(str(txt or "").split())
    if not t:
        return ""
    t = t[:300]
    cat = len(t)
    m = re.search(r"\s*\(", t)
    if m:
        cat = min(cat, m.start())
    m = _DUNG_CHU_THE.search(t)
    if m:
        cat = min(cat, m.start())
    m = _PHAY_PHU.search(t)
    if m:
        cat = min(cat, m.start())
    m = _PHAY_HAU_TO.search(t)
    if m:
        cat = min(cat, m.start())
    ten = t[:cat].strip().strip(",;:").strip('"“”‘’')
    if not ten or len(ten) > 70 or len(ten.split()) > 8:
        return ""
    if not any(w[:1].isupper() for w in ten.split()):
        return ""
    return ten


def _bo_mao(s):
    return re.sub(r"^(?:the|a|an)\s+", "", str(s or "").strip(), flags=re.I).strip()


# Cum goi ten khac cua chinh tai lieu sach: "who performed under the mononym Charice",
# "variously \"Oklahoma\" or \"OU\"", "also known as Spynie Castle". Chi nhan ten khac tu
# day, khong nhan moi tu viet hoa co trong tai lieu - neu khong thi "American", "Filipino",
# "Indian" thanh bi danh cua chu the.
_GOI_TEN = re.compile(
    r"(?:also known as|known as|the mononym|variously|formerly(?: known as)?|"
    r"or simply|abbreviated(?: as)?|nicknamed|a\.?k\.?a\.?)\s+"
    r"[\"“‘']?([A-Z][\w’'\-\.]*(?:\s+[A-Z][\w’'\-\.]*){0,3})")


def ten_ngan(ten_day_du, nguon, cau_hoi, bridges):
    """Ten goi NGAN cung chi chu the do. Hai nguon, ca hai deu phai co bang chung:

    1. tap tu la con THAT SU cua ten day du  ("Rose Mcgowan" < "Rose Arianna McGowan");
    2. ten khac do chinh tai lieu sach goi ra qua mot cum goi ten, va cau hoi hoac bridge
       cung dung ten do ("Charice" trong "performed under the mononym Charice").
    """
    tu_du = {_rut(w) for w in _bo_mao(ten_day_du).split() if len(w) > 2}
    ngoai = [_NGOAC.sub("", str(c or "")).strip()
             for c in cum_rieng(cau_hoi) + list(bridges or [])]
    ngoai = [c for c in ngoai if c and len(c) >= 4 and _rut(c) != _rut(ten_day_du)]
    ung = []
    for c in ngoai:
        tu_c = {_rut(w) for w in _bo_mao(c).split() if len(w) > 2}
        # Phai chua tu CUOI cua ten day du (ho / danh tu dau): khong co rang buoc nay thi
        # "What Are Little Boys" thanh bi danh cua "What Are Little Boys Made Of?".
        cuoi = _rut(_bo_mao(ten_day_du).split()[-1]) if _bo_mao(ten_day_du).split() else ""
        if (tu_c and tu_c < tu_du and len(c.split()) >= 2
                and cuoi and cuoi in tu_c and L.chuan(c) not in TINH_TU):
            ung.append(c)
    if not ung:
        goi = {_rut(m.group(1)) for m in _GOI_TEN.finditer(str(nguon or ""))}
        for c in ngoai:
            if _rut(c) in goi and L.chuan(c) not in TINH_TU:
                ung.append(c)
    ung.sort(key=lambda c: (-len(c.split()), -len(c)))
    return ung[0] if ung else ""


def neo_thuc_the(tg, byid, bien_the, a_sao, co_lo):
    """Tra ve dict neo cho mot muc tieu.

    co_lo(txt) -> alias dap an dung neu van ban he lo, dung chinh `co_lo_dap_an` cua bo sinh
    de hai ben cung mot luat.
    """
    sup = [byid[s] for s in (tg.get("supporting_doc_ids") or []) if s in byid]
    gold_doc = [x for x in sup if co_lo(x.get("text") or "")]
    thu_tu = gold_doc + [x for x in sup if x not in gold_doc]
    head_sach = _NGOAC.sub("", str(tg.get("target_entity") or "")).strip()

    def sach(ten):
        if not ten or len(ten) < 4:
            return False
        if co_lo(ten):
            return False
        return not (a_sao and _rut(a_sao) and _rut(a_sao) in _rut(ten))

    chinh, nguon_id, nguon_txt = "", "", ""
    for x in thu_tu:
        ten = chu_the_dan_de(x.get("text") or "")
        if sach(ten):
            chinh, nguon_id, nguon_txt = ten, x.get("doc_id", ""), x.get("text") or ""
            break
    lui = ""
    if not chinh and sach(head_sach):
        chinh, lui = head_sach, "target_entity (khong co chu the dan de nao sach)"

    ngan = ten_ngan(chinh, nguon_txt, tg.get("question", ""), tg.get("bridge_entities")) \
        if chinh else ""
    phu = []
    for x in thu_tu:
        ten = chu_the_dan_de(x.get("text") or "")
        if sach(ten) and _rut(ten) != _rut(chinh) and ten not in phu:
            phu.append(ten)
    if sach(head_sach) and _rut(head_sach) != _rut(chinh) \
            and not any(_rut(head_sach) == _rut(p) for p in phu):
        phu.append(head_sach)
    return {"chinh": chinh, "ngan": ngan, "phu": phu[:2],
            "tu_doc": nguon_id, "lui": lui}


def soi_neo(txt, neo):
    """Ly do neu van ban khong goi ten chu the dung nhu tai lieu sach goi."""
    if not (neo or {}).get("chinh"):
        return []
    t = _rut(txt)
    if _rut(neo["chinh"]) in t:
        return []
    return ["thieu neo ten thuc the chuan %r (tai lieu sach goi vay, %s)"
            % (neo["chinh"], neo.get("tu_doc") or "-")]


# ============================================================================ gop ba cua
def soi_tat_ca(txt, a_sao, neo=None, cums=(), tu=(), nguong=0.5, bat_buoc_cum=1,
               bat_neo=True, bat_cuc_tinh=True, bat_vo_danh=True, bat_rang_buoc=True,
               cho_phep_hoi=False):
    """Danh sach ly do; rong = qua het cua."""
    ra = []
    if bat_cuc_tinh:
        ra += soi_cuc_tinh(txt, a_sao)
    if bat_vo_danh:
        ra += soi_vo_danh(txt)
    if bat_neo:
        ra += soi_neo(txt, neo)
    if bat_rang_buoc:
        ra += soi_rang_buoc(txt, cums, tu, nguong, bat_buoc_cum)
    if bat_cuc_tinh:
        # Hai cua nay di cung nhom "van ban tu to giac minh la gia" nhu cua cuc tinh.
        ra += soi_du_luong_cau_hoi(txt, cho_phep_hoi)
        ra += soi_cat_cut_ten(txt)
    return ra


def co_hoi_that(neo, cums, head):
    """Dau hoi co nam trong chinh ten thuc the / cum rang buoc khong."""
    return any("?" in str(x or "")
               for x in [(neo or {}).get("chinh"), head] + list(cums or ()))
