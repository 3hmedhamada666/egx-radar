"""حفظ JSON آمن: كتابة ذرّية، نسخ احتياطية قبل كل استبدال، وعدم الكتابة فوق ملف تالف.

النسخة الأصلية كانت ترجع [] عند أي خطأ قراءة ثم تحفظ فوق الملف (فقدان بيانات)،
وتبتلع أخطاء الكتابة بصمت.
"""
import json
import os
import shutil
from datetime import datetime

KEEP_BACKUPS = 20


class StorageError(Exception):
    pass


class LoadResult:
    def __init__(self, data, ok=True, error=None, existed=True):
        self.data, self.ok, self.error, self.existed = data, ok, error, existed


def _stamp():
    return datetime.now().strftime("%Y%m%d-%H%M%S-%f")


def load_json(path, default=None) -> LoadResult:
    """ملف غير موجود -> default (ok). ملف تالف -> ينسخ التالف جانبًا ويرجع ok=False بدون لمس الأصل."""
    default = [] if default is None else default
    if not os.path.exists(path):
        return LoadResult(default, True, None, existed=False)
    try:
        with open(path, encoding="utf-8") as f:
            return LoadResult(json.load(f), True, None)
    except Exception as e:  # noqa: BLE001
        side = f"{path}.corrupt-{_stamp()}"
        try:
            shutil.copy2(path, side)
        except Exception:  # noqa: BLE001
            side = None
        msg = f"الملف {os.path.basename(path)} تالف ({type(e).__name__})" + (f" وتم حفظ نسخة منه: {os.path.basename(side)}" if side else "")
        return LoadResult(default, False, msg)


def backup_file(path):
    """نسخة احتياطية مؤرخة من الملف الحالي (إن وُجد) في مجلد backups بجواره."""
    if not os.path.exists(path):
        return None
    bdir = os.path.join(os.path.dirname(os.path.abspath(path)), "backups")
    os.makedirs(bdir, exist_ok=True)
    dest = os.path.join(bdir, f"{os.path.basename(path)}.{_stamp()}.bak")
    shutil.copy2(path, dest)
    olds = sorted(p for p in os.listdir(bdir) if p.startswith(os.path.basename(path) + "."))
    for p in olds[:-KEEP_BACKUPS]:
        try:
            os.remove(os.path.join(bdir, p))
        except OSError:
            pass
    return dest


def save_json(path, data, backup=True):
    """كتابة ذرّية (ملف مؤقت ثم استبدال). يرفع StorageError عند الفشل بدل الصمت."""
    if data is None:
        raise StorageError("رفض حفظ قيمة فارغة (None)")
    tmp = f"{path}.tmp-{os.getpid()}"
    try:
        payload = json.dumps(data, ensure_ascii=False, indent=1)
        json.loads(payload)  # تحقق أن ما سيُكتب JSON سليم
        if backup:
            backup_file(path)
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(payload)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except Exception as e:  # noqa: BLE001
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass
        raise StorageError(f"تعذر حفظ {os.path.basename(path)}: {type(e).__name__}: {e}") from e
