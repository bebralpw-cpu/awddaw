# Помощник для шахмат

Локальный CLI-помощник для шахмат на Python. Он:

- держит текущую позицию;
- показывает доску, FEN и PGN;
- проверяет легальность ходов через `python-chess`;
- принимает ходы в SAN и UCI: `e4`, `Nf3`, `O-O`, `e2e4`, `e7e8q`;
- показывает список легальных ходов;
- умеет отменить ход;
- дает эвристическую подсказку легального хода.

Подсказка использует встроенный простой поиск по материалу и позиции. Это не Stockfish и не гарантия лучшего хода.

## Запуск

```powershell
cd C:\Users\karaz\chess-assistant
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
.\.venv\Scripts\python chess_assistant.py
```

Если используется системный Python:

```powershell
python -m pip install -r requirements.txt
python chess_assistant.py
```

## Команды

Внутри программы:

- `new` / `новая` — новая партия;
- `show` / `доска` — показать доску;
- `moves` / `ходы` — легальные ходы;
- `move e4` / `ход e4` — сделать ход;
- `e4` — сделать ход без команды;
- `undo` / `отменить` — отменить ход;
- `suggest [1-5]` / `подсказка` — подсказать ход;
- `perfect [1-20]` / `идеальный` — лучший ход через Stockfish, если он установлен;
- `screen [--region L T W H]` / `экран` — снимок экрана + распознавание позиции + лучший ход;
- `analyze [1-5]` / `анализ` — статус и подсказка;
- `status` / `статус` — состояние позиции;
- `fen` — показать FEN;
- `setfen <FEN>` — задать позицию;
- `pgn` — показать PGN;
- `help` / `помощь` — справка;
- `quit` / `выход` — выйти.

Форматы ходов: SAN (`e4`, `exd5`, `Nf3`, `O-O`, `O-O-O`, `e8=Q`) или UCI (`e2e4`, `g1f3`, `e1g1`, `e7e8q`).

## Лучшие ходы через Stockfish

Встроенная эвристика работает без внешнего движка. Для сильного анализа установите Stockfish и положите `stockfish.exe` в `PATH` или в папку проекта, либо задайте `STOCKFISH_PATH`:

```powershell
$env:STOCKFISH_PATH = "C:\tools\stockfish\stockfish.exe"
```

Внутри помощника:

```text
perfect 12
идеальный 12
```

Команда использует Stockfish, если бинарник найден, иначе откатывается на встроенную эвристику. Честно: математически идеальный ход в любой позиции не гарантируется; получается лучший ход, который находит доступный движок с указанной глубиной/временем.

## Видеть экран

Нужны `mss`, `pillow`, `pytesseract`, `opencv-python` (ставятся из `requirements.txt`). OCR-распознавание FEN также требует установленный бинарник Tesseract OCR; без него OCR просто не сработает.

Внутри помощника:

```text
screen
screen --region 100 100 800 800
screen --fen rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1
screen --region 100 100 800 800 --templates templates
screen --region 100 100 800 800 --templates templates --depth 16 --time 0.5
```

Что делает `screen`:
1. снимает весь экран или указанную область;
2. сохраняет скриншот в `screen_capture.png`;
3. пытается найти и проверить FEN в OCR-тексте;
4. если передана `--templates`, пытается распознать 8x8 доску по шаблонам фигур;
5. задает найденную позицию и показывает лучший ход.

Папка `templates` должна содержать изображения фигур, названные по символам FEN: `P.png`, `N.png`, `B.png`, `R.png`, `Q.png`, `K.png`, `p.png`, `n.png`, `b.png`, `r.png`, `q.png`, `k.png` (также принимаются варианты `wP`, `bQ`, `white-king`, `black-rook` и т.п.). Автоматическое распознавание произвольной шахматной программы не гарантируется; при неудаче скриншот сохраняется, а можно передать `--fen` или выполнить `setfen ...`.

Отдельный скрипт также можно запускать напрямую:

```powershell
.\.venv\Scripts\python screen_assistant.py --region 100 100 800 800 --depth 12
```

## GUI и Windows EXE

Есть графический интерфейс `chess_assistant_gui.py`:

```powershell
.\.venv\Scripts\python chess_assistant_gui.py
```

Что делает окно:
- кнопка **Снять экран + лучший ход**;
- поля области экрана `L T W H` для захвата конкретной доски;
- сохранение скриншота;
- OCR FEN, если установлен Tesseract OCR;
- путь к папке с шаблонами фигур;
- путь к `stockfish.exe`;
- глубина и время анализа;
- автообновление;
- рисование доски и подсветка лучшего хода, включая стрелку;
- SVG-модельки фигур (`python-chess` + `tksvg`);
- drag-and-drop фигур курсором, без ручного ввода хода; после перетаскивания запускается быстрый поиск лучшего хода;
- превращение пешки при drag-and-drop;
- поля FEN, ручной ввод хода, отмена хода, копирование FEN;
- кнопка **Применить лучший** для применения подсказанного хода на внутренней доске.

### Сборка EXE

На Windows:

```powershell
cd C:\Users\karaz\chess-assistant
.\build_exe.ps1
```

Результат:

```text
C:\Users\karaz\chess-assistant\dist\chess-assistant-screen.exe
```

Скрипт ставит зависимости, `PyInstaller`, собирает оконное `.exe` без консоли. Запуск:

```powershell
.\dist\chess-assistant-screen.exe
```

Для лучших ходов положите `stockfish.exe` рядом с `.exe`, добавьте его в `PATH`, задайте `STOCKFISH_PATH`, или выберите его в интерфейсе. Без Stockfish используется встроенная эвристика. Для OCR нужен установленный `tesseract.exe`. Для распознавания произвольной шахматной программы на экране могут понадобиться шаблоны фигур; при неудаче можно задать FEN вручную.

Важно: автоматическое видение экрана и идеальность ходов не гарантируются. GUI показывает лучший ход, который находит доступный движок; математически идеальный ход в любой позиции не обещается.

## Проверка

```powershell
python -m unittest discover -s tests -t .
```

## Библиотечное использование

```python
from chess_assistant import ChessAssistant

assistant = ChessAssistant()
assistant.apply_move("e4")
print(assistant.format_board())
print(assistant.legal_moves_san())
print(assistant.suggest(depth=2))
```
