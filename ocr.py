import io
import json
import os
import re
import time
from pathlib import Path

from PIL import Image, ImageOps
from google import genai
from google.genai import types

try:
    import pillow_heif
    pillow_heif.register_heif_opener()
except ImportError:
    pass

OCR_FIELDS = [
    'full_name', 'full_name_kana',
    'company', 'department', 'position',
    'phone', 'mobile', 'fax', 'email', 'website',
    'postal_code', 'address',
    'linkedin', 'twitter',
]

PROMPT = """この画像は名刺です。記載されている情報を抽出してください。

以下のフィールドを JSON で返してください。記載がない項目は null にしてください:
- full_name: 氏名（漢字・英字どちらでも、書かれているまま）
- full_name_kana: フリガナ（カタカナまたはローマ字）
- company: 会社名・組織名・屋号
- department: 部署名
- position: 役職（代表取締役、部長 など）
- phone: 代表電話（固定電話）
- mobile: 携帯電話
- fax: FAX 番号
- email: メールアドレス
- website: 会社ウェブサイト URL
- postal_code: 郵便番号（〒記号は外す。ハイフンは残す）
- address: 住所
- linkedin: LinkedIn URL またはハンドル
- twitter: X (Twitter) URL またはハンドル

電話番号は区切り文字（ハイフンや括弧）が書かれているままを返してください。
複数の電話番号や住所がある場合は、より代表的なものを選んでください。
"""


def _open_image(path):
    img = Image.open(path)
    try:
        img = ImageOps.exif_transpose(img)
    except Exception:
        pass
    if img.mode in ('RGBA', 'P', 'LA'):
        img = img.convert('RGB')
    return img


def _resize_for_ocr(image_path, max_size=1600):
    img = _open_image(image_path)
    img.thumbnail((max_size, max_size))
    buf = io.BytesIO()
    img.save(buf, format='JPEG', quality=90)
    buf.seek(0)
    return buf.read()


def _empty_record():
    return {f: None for f in OCR_FIELDS}


def extract_card(image_path, api_key, model='gemini-2.5-flash'):
    """Send a card image to Gemini and return (fields_dict, raw_response_text)."""
    if not api_key:
        raise ValueError('GEMINI_API_KEY が設定されていません')

    client = genai.Client(api_key=api_key)
    img_bytes = _resize_for_ocr(image_path)

    contents = [
        PROMPT,
        types.Part.from_bytes(data=img_bytes, mime_type='image/jpeg'),
    ]

    config = types.GenerateContentConfig(
        response_mime_type='application/json',
        temperature=0.1,
    )

    retry_delays = [0, 3, 6, 12]
    last_exc = None
    response = None
    for delay in retry_delays:
        if delay:
            time.sleep(delay)
        try:
            response = client.models.generate_content(
                model=model,
                contents=contents,
                config=config,
            )
            last_exc = None
            break
        except Exception as e:
            last_exc = e
            err = str(e)
            if any(s in err for s in ('503', 'UNAVAILABLE', '429', 'RESOURCE_EXHAUSTED')):
                continue
            raise
    if last_exc:
        raise last_exc

    try:
        text = response.candidates[0].content.parts[0].text.strip()
    except Exception:
        text = (response.text or '').strip()

    parsed = _parse_json(text)
    fields = _empty_record()
    for k in OCR_FIELDS:
        v = parsed.get(k)
        if isinstance(v, str):
            v = v.strip()
            if v == '':
                v = None
        fields[k] = v

    return fields, text


def _parse_json(text):
    if not text:
        return {}
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    m = re.search(r'\{.*\}', text, re.DOTALL)
    if m:
        try:
            return json.loads(m.group(0))
        except json.JSONDecodeError:
            return {}
    return {}
