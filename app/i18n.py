import locale

TH = {
    "waiting": "รอ iPhone เชื่อมต่อ",
    "streaming": "กำลังแสดงภาพ",
    "lost": "การเชื่อมต่อหลุด",
    "engine_missing": "ไม่พบตัวรับ AirPlay ในแอป",
    "engine_error": "ตัวรับ AirPlay มีปัญหา กำลังเริ่มใหม่…",
    "engine_crash": "ตัวรับ AirPlay เปิดไม่ได้บนเครื่องนี้",
    "engine_crash_hint": "iPhone จะยังมองไม่เห็นเครื่องนี้ กรุณาส่งข้อความใน ตั้งค่า → บันทึกการทำงาน ให้ผู้พัฒนา (กด บันทึก เพื่อลองใหม่)",
    "how_title": "สะท้อนจอ iPhone มาที่นี่",
    "how1": "1. ให้ iPhone กับคอมอยู่ Wi‑Fi วงเดียวกัน",
    "how2": "2. บน iPhone ปัดเปิด ศูนย์ควบคุม → แตะ \"การสะท้อนหน้าจอ\"",
    "how3": "3. เลือก \"{name}\" แล้วภาพจะขึ้นที่หน้าต่างนี้ทันที",
    "how4": "ใน OBS ใช้ Window Capture จับหน้าต่างนี้ (ดับเบิลคลิกภาพ = เต็มจอ)",
    "lost_banner": "หลุดการเชื่อมต่อ ถ้าภาพไม่กลับมาเองใน 5 วิ ให้แตะ การสะท้อนหน้าจอ → {name} อีกครั้ง (ไม่ต้องจับคู่ใหม่)",
    "settings": "ตั้งค่า",
    "name": "ชื่อที่แสดงบน iPhone",
    "resolution": "ความละเอียด",
    "res_hint": "1440p / 4K ใช้ H.265 อัตโนมัติ (iPhone ต้องรองรับ)",
    "fps": "เฟรมเรต",
    "codec": "การบีบอัด",
    "codec_hint": "H.265 คมกว่าที่บิตเรตเท่ากัน",
    "audio": "ส่งเสียงจาก iPhone ออกลำโพงคอม",
    "sync": "ปรับจังหวะเสียงให้ตรงภาพ",
    "sync_hint": "แอปซิงก์ให้อัตโนมัติแล้ว ถ้ายังรู้สึกว่าไม่ตรง: เสียงมาก่อนภาพ ให้เลื่อนไปทาง + / เสียงช้ากว่าภาพ ให้เลื่อนไปทาง − (มีผลทันที)",
    "language": "ภาษา",
    "apply": "บันทึก",
    "apply_note": "หลังบันทึก ต้องแตะ การสะท้อนหน้าจอ → เลือกเครื่องนี้อีกครั้ง",
    "clean": "ซ่อนแถบ (สำหรับ OBS)",
    "log": "บันทึกการทำงาน",
    "copy_log": "คัดลอกบันทึก",
    "copied": "คัดลอกแล้ว",
    "fps_label": "{fps:.0f} fps",
    "about": "ScreenLink ใช้ UxPlay (GPL-3.0) เป็นตัวรับ AirPlay",
    "network": "เครือข่ายที่ให้ iPhone มองเห็น",
    "network_auto": "อัตโนมัติ (แนะนำ)",
    "network_hint": "ถ้าคอมมีหลายการ์ดเครือข่าย/VPN ให้เลือกตัวที่ต่อ Wi‑Fi เดียวกับ iPhone",
    "fw_fix": "แก้ปัญหา iPhone มองไม่เห็น (Firewall)",
    "net_ok": "✓ เครื่องนี้ประกาศตัวบนเครือข่ายแล้ว ({ip})",
    "net_bad": "⚠ ตัวรับยังไม่ตอบบนเครือข่าย ({ip}) ลองเลือกเครือข่ายอื่นใน ตั้งค่า",
    "net_fw": "ถ้า iPhone ยังไม่เห็นชื่อนี้: ตั้งค่า → \"แก้ปัญหา iPhone มองไม่เห็น\" แล้วกด Yes",
    "firewall": "ปุ่มด้านบนจะอนุญาตตัวรับ AirPlay ใน Windows Firewall ทุกประเภทเครือข่าย (Wi‑Fi บ้านมักถูกตั้งเป็น \"สาธารณะ\")",
}

EN = {
    "waiting": "Waiting for iPhone",
    "streaming": "Mirroring",
    "lost": "Connection lost",
    "engine_missing": "AirPlay engine not found in this build",
    "engine_error": "AirPlay engine problem, restarting…",
    "engine_crash": "The AirPlay engine can't run on this computer",
    "engine_crash_hint": "The iPhone won't see this computer. Please send Settings → Activity log to the developer (press Save to retry)",
    "how_title": "Mirror your iPhone here",
    "how1": "1. Put the iPhone and this computer on the same Wi‑Fi",
    "how2": "2. On the iPhone open Control Center → tap \"Screen Mirroring\"",
    "how3": "3. Pick \"{name}\" and the picture appears in this window",
    "how4": "In OBS use Window Capture on this window (double-click = fullscreen)",
    "lost_banner": "Connection lost. If it doesn't come back in 5 s, tap Screen Mirroring → {name} again (no re-pairing)",
    "settings": "Settings",
    "name": "Name shown on the iPhone",
    "resolution": "Resolution",
    "res_hint": "1440p / 4K use H.265 automatically (iPhone must support it)",
    "fps": "Frame rate",
    "codec": "Codec",
    "codec_hint": "H.265 is sharper at the same bitrate",
    "audio": "Play iPhone audio on this computer",
    "sync": "Audio / video sync",
    "sync_hint": "Synced automatically. If it still feels off: sound before picture → move towards +, sound after picture → move towards − (applies instantly)",
    "language": "Language",
    "apply": "Save",
    "apply_note": "After saving, tap Screen Mirroring → this computer again",
    "clean": "Hide bars (for OBS)",
    "log": "Activity log",
    "copy_log": "Copy log",
    "copied": "Copied",
    "fps_label": "{fps:.0f} fps",
    "about": "ScreenLink uses UxPlay (GPL-3.0) as its AirPlay engine",
    "network": "Network the iPhone is on",
    "network_auto": "Automatic (recommended)",
    "network_hint": "If this PC has several adapters or a VPN, pick the one on the iPhone's Wi‑Fi",
    "fw_fix": "Fix: iPhone can't see this PC (Firewall)",
    "net_ok": "✓ This computer is announcing itself on the network ({ip})",
    "net_bad": "⚠ The receiver isn't answering on the network ({ip}). Try another network in Settings",
    "net_fw": "If the iPhone still doesn't list it: Settings → \"Fix: iPhone can't see this PC\" and press Yes",
    "firewall": "The button above allows the AirPlay engine through Windows Firewall on every network type (home Wi‑Fi is often set to \"Public\")",
}


def default_lang():
    try:
        loc = (locale.getlocale()[0] or "").lower()
    except Exception:
        loc = ""
    return "th" if loc.startswith("th") else "en"


def tr(lang, key, **kw):
    s = (TH if lang == "th" else EN).get(key) or EN.get(key, key)
    return s.format(**kw) if kw else s
