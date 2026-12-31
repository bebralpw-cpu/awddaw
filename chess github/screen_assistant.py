#!/usr/bin/env python3
"""Screen capture + best-move integration for the chess assistant.

Automatic board reading is intentionally best-effort:
- it can read a FEN printed in the screenshot if OCR is available;
- it can match pieces if you provide a template directory;
- you can always pass --fen explicitly or set the board manually.

No local tool can honestly promise mathematically perfect chess in every
position. This uses Stockfish when available and falls back to the built-in
heuristic. The screenshot itself is saved so it can be inspected.
"""

from __future__ import annotations

import re
import shlex
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import chess

from chess_assistant import ChessAssistant, format_suggestion


PIECE_SYMBOLS = ("P", "N", "B", "R", "Q", "K", "p", "n", "b", "r", "q", "k")
FEN_RE = re.compile(r"(?P<fen>\S+\s+\S+\s+\S+\s+\S+\s+\d+\s+\d+)")


class ScreenCaptureError(RuntimeError):
    """Raised when a screenshot cannot be captured."""


class BoardRecognitionError(ValueError):
    """Raised when a chess board cannot be reconstructed from an image."""


@dataclass(frozen=True)
class ScreenOptions:
    region: Optional[tuple[int, int, int, int]] = None
    board_region: Optional[tuple[int, int, int, int]] = None
    templates_dir: Optional[str] = None
    screenshot: str = "screen_capture.png"
    fen: Optional[str] = None
    depth: int = 8
    time_limit: float = 0.05
    engine_path: Optional[str] = None
    use_ocr: bool = True


def capture_screen(region: Optional[tuple[int, int, int, int]] = None):
    """Capture the primary monitor or a region (left, top, width, height)."""

    try:
        import mss
        from PIL import Image
    except ImportError as exc:
        raise ScreenCaptureError(
            "Для захвата экрана установите mss и Pillow: "
            "python -m pip install mss pillow"
        ) from exc

    with mss.mss() as sct:
        if region is None:
            monitor = sct.monitors[1] if len(sct.monitors) > 1 else sct.monitors[0]
        else:
            left, top, width, height = region
            monitor = {"left": int(left), "top": int(top), "width": int(width), "height": int(height)}

        shot = sct.grab(monitor)
        return Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")


def ocr_image(image) -> str:
    """Best-effort OCR. Returns an empty string if OCR is unavailable."""

    try:
        import pytesseract
    except ImportError:
        return ""

    try:
        return pytesseract.image_to_string(image)
    except Exception:
        # pytesseract raises TesseractNotFoundError, OSError, etc. depending
        # on version. OCR is optional; FEN can be supplied explicitly.
        return ""


def extract_fen_from_text(text: str) -> Optional[str]:
    """Find and validate a full FEN string in OCR output."""

    for match in FEN_RE.finditer(text or ""):
        fen = match.group("fen").strip()
        try:
            board = chess.Board(fen)
        except ValueError:
            continue
        if board.is_valid():
            return board.fen()
    return None


def recognize_board(
    image,
    templates_dir: str,
    board_region: Optional[tuple[int, int, int, int]] = None,
    match_threshold: float = 0.55,
) -> chess.Board:
    """Reconstruct a board from an 8x8 screenshot using piece templates.

    `templates_dir` should contain images named by piece symbol, e.g. P.png,
    n.png, wK.png, bQ.png, etc. `board_region` is (left, top, width, height).
    """

    try:
        import cv2
        import numpy as np
    except ImportError as exc:
        raise BoardRecognitionError(
            "Для распознавания доски установите opencv-python: "
            "python -m pip install opencv-python"
        ) from exc

    rgb = np.array(image.convert("RGB"))
    bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)

    if board_region is not None:
        left, top, width, height = [int(v) for v in board_region]
        left = max(0, min(left, bgr.shape[1] - 1))
        top = max(0, min(top, bgr.shape[0] - 1))
        width = max(1, min(width, bgr.shape[1] - left))
        height = max(1, min(height, bgr.shape[0] - top))
        bgr = bgr[top : top + height, left : left + width]

    img_h, img_w = bgr.shape[:2]
    size = min(img_h, img_w)
    if size < 16:
        raise BoardRecognitionError("Слишком маленькая область доски для распознавания.")

    square_size = size // 8
    usable = square_size * 8
    x_offset = (img_w - usable) // 2
    y_offset = (img_h - usable) // 2
    board_img = bgr[y_offset : y_offset + usable, x_offset : x_offset + usable]

    templates = _load_templates(cv2, templates_dir)
    if not templates:
        raise BoardRecognitionError(f"Не найдены шаблоны фигур в {templates_dir!r}.")

    board = chess.Board(fen=None)
    board.clear()
    board.turn = chess.WHITE
    board.castling_rights = chess.BB_EMPTY
    board.ep_square = None
    board.halfmove_clock = 0
    board.fullmove_number = 1

    for rank in range(8):
        for file_index in range(8):
            square_img = board_img[
                rank * square_size : (rank + 1) * square_size,
                file_index * square_size : (file_index + 1) * square_size,
            ]
            symbol = _classify_square(cv2, square_img, templates, match_threshold)
            if symbol is None:
                continue
            square = chess.square(file_index, 7 - rank)
            board.set_piece_at(square, chess.Piece.from_symbol(symbol))

    if not board.is_valid():
        raise BoardRecognitionError("Распознанная позиция некорректна (например, нет королей или есть лишние фигуры).")
    return board


def analyze_screen(assistant: ChessAssistant, arg: str = "") -> str:
    """Capture screen, try to recover a board, then return the best move."""

    opts = _parse_screen_args(arg)

    try:
        image = capture_screen(opts.region)
    except ScreenCaptureError as exc:
        return f"Не удалось снять экран: {exc}"
    except Exception as exc:
        return f"Не удалось снять экран: {exc}"

    screenshot_path = Path(opts.screenshot).expanduser().resolve()
    try:
        screenshot_path.parent.mkdir(parents=True, exist_ok=True)
        image.save(screenshot_path)
    except OSError as exc:
        return f"Не удалось сохранить скриншот {screenshot_path}: {exc}"

    board: Optional[chess.Board] = None
    recognition_method = ""

    if opts.fen:
        try:
            board = _board_from_fen(opts.fen)
            recognition_method = "FEN вручную"
        except ValueError as exc:
            return f"Некорректный FEN: {exc}. Скриншот сохранен: {screenshot_path}"

    if board is None and opts.use_ocr:
        fen = extract_fen_from_text(ocr_image(image))
        if fen is not None:
            board = _board_from_fen(fen)
            recognition_method = "FEN через OCR"

    if board is None and opts.templates_dir:
        try:
            board = recognize_board(
                image,
                templates_dir=opts.templates_dir,
                board_region=opts.board_region,
            )
            recognition_method = "шаблоны фигур"
        except BoardRecognitionError as exc:
            return (
                f"Скриншот сохранен: {screenshot_path}. "
                f"Не удалось распознать доску по шаблонам: {exc}. "
                "Можно использовать setfen ... или screen --fen <FEN>."
            )

    if board is None:
        return (
            f"Скриншот сохранен: {screenshot_path}. "
            "Не удалось автоматически определить FEN или позицию на доске. "
            "Укажите область доски: screen --region L T W H; "
            "передайте позицию: screen --fen <FEN>; "
            "или используйте screen --templates <папка_с_шаблонами_фигур>."
        )

    assistant.set_fen(board.fen())
    suggestion = assistant.suggest_perfect(
        depth=opts.depth,
        time_limit=opts.time_limit,
        engine_path=opts.engine_path,
    )

    lines = [
        f"Скриншот сохранен: {screenshot_path}",
        f"Распознавание: {recognition_method}",
        f"FEN: {assistant.fen()}",
        format_suggestion(suggestion),
    ]
    return "\n".join(lines)


def _board_from_fen(fen: str) -> chess.Board:
    board = chess.Board(fen.strip())
    if not board.is_valid():
        raise ValueError(f"некорректная позиция: {board.status().name}")
    return board


def _parse_screen_args(arg: str) -> ScreenOptions:
    args = shlex.split(arg or "")
    if args and args[0].lower() in {"full", "screen"}:
        args = args[1:]

    region: Optional[tuple[int, int, int, int]] = None
    board_region: Optional[tuple[int, int, int, int]] = None
    templates_dir: Optional[str] = None
    screenshot = "screen_capture.png"
    fen: Optional[str] = None
    depth = 8
    time_limit = 0.05
    engine_path: Optional[str] = None
    use_ocr = True

    i = 0
    while i < len(args):
        item = args[i]
        if item == "--region":
            region, i = _read_int_tuple(args, i, 4)
        elif item in {"--board-region", "--board"}:
            board_region, i = _read_int_tuple(args, i, 4)
        elif item == "--templates":
            templates_dir = args[i + 1]
            i += 2
        elif item == "--screenshot":
            screenshot = args[i + 1]
            i += 2
        elif item == "--fen":
            next_token = args[i + 1]
            if len(next_token.split()) >= 6:
                fen = next_token
                i += 2
            else:
                # FEN has spaces; accept quoted FEN or unquoted six-field FEN.
                fen_parts = [next_token]
                while len(" ".join(fen_parts).split()) < 6:
                    next_index = i + 1 + len(fen_parts)
                    if next_index >= len(args) or args[next_index].startswith("--"):
                        break
                    fen_parts.append(args[next_index])
                fen = " ".join(fen_parts)
                i += 1 + len(fen_parts)
        elif item == "--depth":
            depth = max(1, min(int(args[i + 1]), 50))
            i += 2
        elif item in {"--time", "--time-limit"}:
            time_limit = max(0.01, float(args[i + 1]))
            i += 2
        elif item in {"--engine", "--stockfish"}:
            engine_path = args[i + 1]
            i += 2
        elif item == "--no-ocr":
            use_ocr = False
            i += 1
        elif item == "--region4":
            # Convenience for users who prefer a single quoted region string.
            values = [int(x) for x in args[i + 1].replace(",", " ").split()]
            if len(values) != 4:
                raise ValueError("--region4 ожидает 'left top width height'.")
            region = (values[0], values[1], values[2], values[3])
            i += 2
        else:
            i += 1

    return ScreenOptions(
        region=region,
        board_region=board_region,
        templates_dir=templates_dir,
        screenshot=screenshot,
        fen=fen,
        depth=depth,
        time_limit=time_limit,
        engine_path=engine_path,
        use_ocr=use_ocr,
    )


def _read_int_tuple(args: list[str], start: int, count: int) -> tuple[tuple[int, ...], int]:
    try:
        values = tuple(int(args[start + 1 + j]) for j in range(count))
    except (IndexError, ValueError) as exc:
        raise ValueError(f"{args[start]} ожидает {count} целых числа.") from exc
    return values, start + 1 + count


def _load_templates(cv2, templates_dir: str) -> dict[str, object]:
    directory = Path(templates_dir).expanduser()
    templates: dict[str, object] = {}
    if not directory.exists():
        return templates

    for path in directory.iterdir():
        if not path.is_file():
            continue
        image = cv2.imread(str(path), cv2.IMREAD_UNCHANGED)
        if image is None:
            continue

        key = path.stem
        # Accept P.png, wP.png, white-pawn.png style names where possible.
        lowered = key.lower()
        symbol = None
        for candidate in PIECE_SYMBOLS:
            if key == candidate or lowered == candidate.lower():
                symbol = candidate
                break
        if symbol is None:
            aliases = {
                "wp": "P", "wpawn": "P", "white-pawn": "P",
                "wn": "N", "wknight": "N", "white-knight": "N",
                "wb": "B", "wbishop": "B", "white-bishop": "B",
                "wr": "R", "wrook": "R", "white-rook": "R",
                "wq": "Q", "wqueen": "Q", "white-queen": "Q",
                "wk": "K", "wking": "K", "white-king": "K",
                "bp": "p", "bpawn": "p", "black-pawn": "p",
                "bn": "n", "bknight": "n", "black-knight": "n",
                "bb": "b", "bbishop": "b", "black-bishop": "b",
                "br": "r", "brook": "r", "black-rook": "r",
                "bq": "q", "bqueen": "q", "black-queen": "q",
                "bk": "k", "bking": "k", "black-king": "k",
            }
            symbol = aliases.get(lowered)
        if symbol is None:
            continue

        if image.ndim == 3 and image.shape[2] == 4:
            image = cv2.cvtColor(image, cv2.COLOR_BGRA2BGR)
        elif image.ndim == 2:
            image = cv2.cvtColor(image, cv2.COLOR_GRAY2BGR)
        templates[symbol] = image

    return templates


def _classify_square(cv2, square_img, templates: dict[str, object], threshold: float) -> Optional[str]:
    if square_img.size == 0:
        return None

    best_symbol = None
    best_score = -1.0
    for symbol, template in templates.items():
        if not hasattr(template, "shape"):
            continue
        template_img = template  # type: ignore[assignment]
        resized = cv2.resize(square_img, (template_img.shape[1], template_img.shape[0]))
        try:
            result = cv2.matchTemplate(resized, template_img, cv2.TM_CCOEFF_NORMED)
            _, max_val, _, _ = cv2.minMaxLoc(result)
        except cv2.error:
            continue
        if max_val > best_score:
            best_score = float(max_val)
            best_symbol = symbol

    if best_symbol is None or best_score < threshold:
        return None
    return best_symbol


def main(argv: Optional[list[str]] = None) -> int:
    assistant = ChessAssistant()
    args = argv if argv is not None else sys.argv[1:]
    print(analyze_screen(assistant, " ".join(args)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
