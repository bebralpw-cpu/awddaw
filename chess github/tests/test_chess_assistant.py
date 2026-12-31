import unittest

import chess

from chess_assistant import ChessAssistant, IllegalMoveError, execute_command


class ChessAssistantTests(unittest.TestCase):
    def test_initial_position_and_legal_moves(self) -> None:
        assistant = ChessAssistant()
        self.assertEqual(assistant.fen(), chess.STARTING_FEN)
        self.assertIn("e4", assistant.legal_moves_san())
        self.assertIn("e2e4", assistant.legal_moves_uci())
        self.assertEqual(len(assistant.legal_moves_san()), 20)

    def test_apply_san_and_uci_moves(self) -> None:
        assistant = ChessAssistant()
        assistant.apply_move("e4")
        assistant.apply_move("e7e5")
        assistant.apply_move("Nf3")
        self.assertEqual(assistant.legal_moves_san().count("Nf6"), 1)
        self.assertTrue(assistant.board.is_valid())

    def test_illegal_move_is_rejected(self) -> None:
        assistant = ChessAssistant()
        with self.assertRaises(IllegalMoveError):
            assistant.apply_move("e5")
        with self.assertRaises(IllegalMoveError):
            assistant.apply_move("e2e5")
        self.assertEqual(assistant.fen(), chess.STARTING_FEN)

    def test_undo_restores_position(self) -> None:
        assistant = ChessAssistant()
        original_fen = assistant.fen()
        assistant.apply_move("e4")
        undone = assistant.undo()
        self.assertEqual(undone.uci(), "e2e4")
        self.assertEqual(assistant.fen(), original_fen)
        with self.assertRaises(IllegalMoveError):
            assistant.undo()

    def test_set_fen(self) -> None:
        fen = "rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq - 0 1"
        assistant = ChessAssistant()
        assistant.set_fen(fen)
        self.assertEqual(assistant.fen(), fen)
        self.assertTrue(assistant.board.turn == chess.BLACK)

    def test_suggest_returns_legal_move_and_does_not_mutate_board(self) -> None:
        assistant = ChessAssistant()
        before = assistant.fen()
        suggestion = assistant.suggest(depth=2)
        self.assertIsNotNone(suggestion)
        assert suggestion is not None
        self.assertIn(suggestion.move, assistant.board.legal_moves)
        self.assertEqual(assistant.fen(), before)
        self.assertEqual(suggestion.uci, suggestion.move.uci())

    def test_no_suggestion_when_no_legal_moves(self) -> None:
        # Fool's mate: White is checkmated.
        assistant = ChessAssistant()
        assistant.set_fen("rnb1kbnr/pppp1ppp/8/4p3/6Pq/5P2/PPPPP2P/RNBQKBNR w KQkq - 1 3")
        self.assertTrue(assistant.board.is_checkmate())
        self.assertIsNone(assistant.suggest())
        self.assertEqual(assistant.legal_moves_san(), [])

    def test_execute_command_move_and_undo(self) -> None:
        assistant = ChessAssistant()
        result = execute_command(assistant, "e4")
        self.assertTrue(result.show_board)
        self.assertIn("e2e4", result.message)
        self.assertEqual(assistant.board.peek().uci(), "e2e4")

        result = execute_command(assistant, "отменить")
        self.assertTrue(result.show_board)
        self.assertEqual(assistant.fen(), chess.STARTING_FEN)

    def test_execute_command_help_and_quit(self) -> None:
        assistant = ChessAssistant()
        self.assertIn("suggest", execute_command(assistant, "help").message)
        self.assertTrue(execute_command(assistant, "выход").quit)

    def test_pgn_output(self) -> None:
        assistant = ChessAssistant()
        assistant.apply_move("e4")
        pgn = assistant.pgn()
        self.assertIn("1. e4", pgn)


if __name__ == "__main__":
    unittest.main()
