"""Фоновое обновление отчётов iiko и запуск из планировщика Windows."""
from contextlib import contextmanager
from datetime import date, timedelta
from html import escape
import json
import os
from tempfile import NamedTemporaryFile
from threading import Lock, Thread
from time import sleep

from src.domain.order_policy import moscow_now
from src.infrastructure.app_config import appdata_env_path
from src.infrastructure.iiko_import import import_day
from src.infrastructure.iiko_reader import IikoError, session, settings
from src.infrastructure.report_storage import ReportValidationError


def pending_days(today, checkpoint, archive, history, requested=None):
    yesterday = today - timedelta(days=1)
    if requested is not None:
        return [requested] if requested <= yesterday else []
    if checkpoint:
        first = date.fromisoformat(checkpoint) + timedelta(days=1)
    else:
        # В старой версии отметки есть за отдельные дни. Заполняем разрыв между
        # первым проверенным днём и вчера. Без истории берём дату последнего Excel.
        previous = [date.fromisoformat(day) for day in history if day < str(today)]
        sales = [date.fromisoformat(r.period_end) for r in archive
                 if r.report_type == 'sales' and r.period_end <= str(yesterday)]
        first = min(previous) if previous else max(sales, default=yesterday)
    return [first + timedelta(days=i) for i in range((yesterday - first).days + 1)]


@contextmanager
def process_lock(path):
    with path.open('a+b') as handle:
        handle.seek(0)
        try:
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            yield False
        else:
            yield True


class IikoSync:
    def __init__(self, storage, menu):
        self.storage = storage
        self.menu = menu
        self.lock = Lock()
        self.path = appdata_env_path().with_name('iiko-sync.json')

    def configured(self):
        try:
            values = settings()
            return all(values.get(k) for k in ('IIKO_BASE_URL', 'IIKO_LOGIN', 'IIKO_PASSWORD'))
        except (OSError, UnicodeError):
            return False

    def state(self):
        try:
            return json.loads(self.path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return {}

    def _save(self, state):
        self._write(self.path, json.dumps(state, ensure_ascii=False).encode())

    def hourly_path(self, day):
        return self.path.parent / 'iiko-hourly' / f'iiko-hourly-{day.isoformat()}.csv'

    def _save_hourly(self, day, content):
        self._write(self.hourly_path(day), content)

    def _write(self, target, content):
        target.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=target.parent, delete=False) as handle:
            handle.write(content)
            path = type(self.path)(handle.name)
        try:
            path.replace(target)
        finally:
            path.unlink(missing_ok=True)

    def start(self, day=None):
        if not self.configured() or not self.lock.acquire(blocking=False):
            return False
        Thread(target=self._run, args=(day,), daemon=True, name='iiko-sync').start()
        return True

    def start_daily(self):
        def loop():
            while True:
                self.start()
                sleep(3600)
        Thread(target=loop, daemon=True, name='iiko-daily').start()

    def _run(self, day):
        try:
            with process_lock(self.path.with_suffix('.lock')) as acquired:
                if acquired:
                    self._sync(day)
        finally:
            self.lock.release()

    def _sync(self, day):
        state = self.state()
        try:
            today = moscow_now().date()
            checkpoint = state.get('covered_through')
            if day is None and checkpoint == str(today - timedelta(days=1)):
                return
            storage = self.storage()
            history = state.setdefault('days', {})
            archive = storage.list() if not checkpoint and day is None else []
            due = pending_days(today, checkpoint, archive, history, day)
            if not due:
                return
            gaps = []
            with session() as reader:
                menu = self.menu()
                for d in due:
                    if day is not None or not history.get(str(d), {}).get('hourly'):
                        try:
                            summary = import_day(reader, storage, d, menu, state.get('department'),
                                                 save_hourly=self._save_hourly)
                        except IikoError as error:
                            gaps.append(f'{d:%d.%m.%Y} — {error}')
                        else:
                            state['department'] = summary.pop('department')
                            history[str(d)] = {**summary, 'checked': str(today), 'hourly': True}
                    if day is None and not gaps:
                        state['covered_through'] = str(d)
                    if gaps:
                        state['error'] = ' · '.join(gaps[-7:])
                    else:
                        state.pop('error', None)
                    self._save(state)
        except (IikoError, OSError, ReportValidationError, ValueError, KeyError, TypeError, ArithmeticError) as error:
            state = self.state()
            state['error'] = str(error) if isinstance(error, IikoError) else 'Не удалось сохранить или прочитать отчёты iiko.'
            try:
                self._save(state)
            except OSError:
                pass

    def run_once(self):
        if self.configured() and self.lock.acquire(blocking=False):
            self._run(None)
        return int(bool(self.state().get('error')))

    def render(self):
        if not self.configured():
            return ''
        state = self.state()
        today = moscow_now().date()
        yesterday = str(today - timedelta(days=1))
        failure = f'<p class="error">{escape(state["error"])}</p>' if state.get('error') else ''
        progress = ('Идёт загрузка. Обновите страницу через несколько секунд.' if self.lock.locked() else
                    'Вчерашний день проверен.' if yesterday in state.get('days', {}) else
                    'Вчерашний день ещё не проверен.')
        rows = []
        for day, v in sorted(state.get('days', {}).items(), reverse=True)[:7]:
            link = f'<a href="/reports/iiko/hourly/{escape(day)}">CSV</a>' if v.get('hourly') else '—'
            rows.append(f"<tr><td>{escape(day)}</td><td>{v['checks']}</td><td>{v['retreat']}</td>"
                        f"<td>{v['staff']}</td><td>{v['saved']}</td><td>{link}</td></tr>")
        table = ('<table><thead><tr><th>Дата</th><th>Чеков</th><th>Актов «Ретрит»</th>'
                 '<th>Актов питания</th><th>Новых файлов</th><th>Продажи по часам</th></tr></thead><tbody>'
                 + ''.join(rows) + '</tbody></table>') if rows else ''
        return f'''<section><h2>Загрузка из iiko</h2><p>{progress}</p>{failure}{table}
<form method="post" action="/reports/iiko">
<label for="iiko-date">Дата закрытого дня</label>
<input id="iiko-date" name="day" type="date" max="{yesterday}" value="{yesterday}" required>
<button type="submit">Проверить и загрузить</button>
</form><p class="muted">При запуске программа загружает пропущенные дни и вчерашний день.
Час продажи взят по времени закрытия чека. Отчёты сохраняются на этом компьютере.</p></section>'''
