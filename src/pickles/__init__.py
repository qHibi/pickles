from lark import Lark
from pathlib import Path

from .interpreter import Program
from .errors import PKError

pickles = Path(__file__).resolve().parent
src = pickles.parent
tests = src / "tests"

def create_env(
    with_interpreter = False
):
    parser = Lark.open(
        "grammar.lark",
        rel_to=__file__,
        start="start",
        parser="lalr",
        propagate_positions=True
    )
    if with_interpreter:
        return parser, Program()
    return parser, None

def run_tests():
    parser, _ = create_env()

    for test in tests.glob("*.pk"):
        print("Parsing:", test)
        src = test.read_text()
        tree = parser.parse(src)
        
        print(tree.pretty(), "\n==output==")

        pg = Program()
        pg.source = src
        pg.visit(tree)

        print("==end of output==\n")

def main():
    parser, pg = create_env(True)
    while True:
        src = input(">>> ")
        try:
            tree = parser.parse(src)
            pg.source=src
            pg.visit(tree)
        except Exception as e:
            print(e)
