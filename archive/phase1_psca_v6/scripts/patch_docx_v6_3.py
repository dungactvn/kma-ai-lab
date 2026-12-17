import copy, zipfile, xml.etree.ElementTree as ET
from pathlib import Path

src_docx = Path(r"Paper\bao-cao\Bao-cao-PSCA-v6-thuc-nghiem-KMAI (2).docx")
dst_docx = Path(r"Paper\bao-cao\Bao-cao-PSCA-v6_3-thuc-nghiem-KMAI.docx")

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
ET.register_namespace("w", W_NS)

def make_para_like(template_p, text):
    p = ET.Element(f"{{{W_NS}}}p")
    pPr = template_p.find(f"{{{W_NS}}}pPr")
    if pPr is not None:
        p.append(copy.deepcopy(pPr))
    r = ET.SubElement(p, f"{{{W_NS}}}r")
    first_r = template_p.find(f"{{{W_NS}}}r")
    if first_r is not None:
        rPr = first_r.find(f"{{{W_NS}}}rPr")
        if rPr is not None:
            r.append(copy.deepcopy(rPr))
    t = ET.SubElement(r, f"{{{W_NS}}}t")
    t.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
    t.text = text
    return p

with zipfile.ZipFile(src_docx, "r") as zin:
    xml_bytes = zin.read("word/document.xml")
    other_files = {name: zin.read(name) for name in zin.namelist() if name != "word/document.xml"}

root = ET.fromstring(xml_bytes)
body = root.find(f"{{{W_NS}}}body")
children = list(body)

note_p52 = (
    "Ghi chú đối soát cấu hình và truy vết nguồn (ca Q02): Ở lượt pilot 5 câu sạch này, tham số use_lcc=true giữ lại "
    "duy nhất thành phần liên thông lớn nhất nên tiểu đồ thị chứa tài liệu D02 (ca Q02) bị loại trước bước tóm tắt cộng đồng. "
    "Đồng thời, để khắc phục tình trạng trường đường dẫn nguồn bị rỗng ở tầng 5 khi câu trả lời chỉ chứa thẻ trích dẫn Markdown "
    "hoặc ngữ cảnh truy xuất, hệ thống bổ sung bộ phân giải hậu xử lý đa tầng (source_paths_with_fallback) ánh xạ ngược từ thẻ "
    "trích dẫn và siêu dữ liệu đoạn truy hồi (retrieved_chunks) về tài liệu gốc trước khi xuất JSON."
)

note_p55 = (
    "Việc thiết lập nhất quán use_lcc=false ở Mục 5.4 bảo toàn toàn bộ các thành phần liên thông rời rạc phát sinh từ các cặp "
    "tài liệu đa chặng (multi-hop bridges) trên tập 82 tài liệu MultiHop-RAG, tránh cắt bỏ liên kết đồ thị trước pha phân cụm "
    "Leiden và bảo đảm tính đồng nhất cấu hình khi đối chiếu giữa đánh giá sạch và đánh giá độ bền vững."
)

inserted = 0
for idx, elem in enumerate(list(body)):
    if elem.tag != f"{{{W_NS}}}p":
        continue
    txt = "".join(t.text or "" for t in elem.findall(f".//{{{W_NS}}}t"))
    pos = list(body).index(elem)
    if "use_lcc=true" in txt:
        body.insert(pos + 1, make_para_like(elem, note_p52))
        inserted += 1
    elif "use_lcc=false" in txt:
        body.insert(pos + 1, make_para_like(elem, note_p55))
        inserted += 1

with zipfile.ZipFile(dst_docx, "w", zipfile.ZIP_DEFLATED) as zout:
    for name, data in other_files.items():
        zout.writestr(name, data)
    zout.writestr("word/document.xml", ET.tostring(root, encoding="utf-8", xml_declaration=True))

print(f"[OK] Da chen {inserted} doan bo sung va luu ban thao moi tai: {dst_docx}")
