"""Сверяет лексер, парсер и компилятор на SweetKey с версиями на Python.

Запуск: python compare.py
"""
import subprocess
import tempfile
from pathlib import Path

import sweetkey

HERE = Path(__file__).resolve().parent

# Программы с ошибками (тело между заголовком и //end)
BAD = [
    "x = $", "x = 'abc", "if x:\n    y()\n  z()", "if x:\n\ty()", "/abc",
    "x = (1,", "x = ", "if x\n    y()", "a < b < c", "x", "1 = 2",
    "def f(:\n    pass", "for in x:\n    pass", "x = y[]", "loop.stop()",
    "struct A:\n    x: int\n    x: int",
]


# Программы для проверки компилятора: сравнивается то, что они выводят
PROGRAMS = {
    "фибоначчи": """def fib(n: int) -> int:
    if n < 2:
        return n
    return fib(n - 1) + use.fib(n - 2)
for i in range(10):
    print(fib(i))""",
    "строки": """def greet(who):
    print('Привет, ' + who + '!')
greet('мир')
s = 'ёлка?"\\'
print(len(s))
print(s[0] + s[-1] + s[1:3] + s[:2] + s[2:])
for ch in s:
    print(str(ord(ch)) + ' ' + chr(ord(ch)))
print('лк' in s)
print('x' not in s)""",
    "циклы": """for x in range(0, 5) name='outer':
    for y in range(0, 5) name='inner':
        if x == 2 and y == 2:
            loop.break('outer')
        elif y == 3:
            loop.continue('outer')
        print(str(x) + ',' + str(y))
i = 10
while i > 0:
    i -= 3
    print(i)
loop:
    i += 1
    if i == 3:
        loop.break()
for k in range(10, 0, -4):
    print(k)""",
    "порядок вычислений": """var.global n = 0
def tick():
    n += 1
    return n
def pair(a: int, b: int):
    print(str(a) + str(b))
pair(tick(), tick())
print(tick() * 10 + tick())
print(-7 / 2)
print(~5 & 0xFF)
print(not (1 < 2) or true)""",
    "типы без аннотаций": """def show(v):
    print(v)
def sign(x):
    if x < 0:
        return 'минус'
    else:
        return 'плюс'
def down(k):
    if k > 0:
        print(k)
        down(k - 1)
show(1)
show('два')
show(true)
print(sign(-3))
down(3)""",
    "списки": """def total(xs: list[int]) -> int:
    s = 0
    for x in xs:
        s += x
    return s
var.global log: list[int] = []
def tick():
    log.append(len(log) + 1)
    return len(log)
xs: list[int] = [1, 2, 3]
xs.append(tick())
xs[0] += 10
xs[-1] = tick()
print(total(xs))
print(total([]))
print(total(xs[1:]))
print(xs.pop())
print(2 in xs)
print(9 not in xs)
m = [['a'], ['b', 'c']]
m[1][0] += 'x'
print(', '.join(m[1]))
e: list[str] = []
print(len(e))
log[tick() - 1] += tick()
print(total(log))""",
    "структуры": """struct Node:
    name: str
    kids: list[Node]
    next: Node
def walk(n: Node, depth: int):
    print(str(depth) + ' ' + n.name)
    for k in n.kids:
        walk(k, depth + 1)
root = Node('root', [], none)
root.kids.append(Node('a', [], none))
root.kids[0].kids.append(Node('b', [], root))
root.kids[0].name += '!'
walk(root, 0)
print(root.next == none)
print(root.kids[0].kids[0].next.name)""",
    "обращение к none": "struct A:\n    b: A\na = A(none)\nprint(a.b.b == none)",
    "индекс за границей": "x = [1]\nprint(x[3])",
    "пустой список": "x = []",
    "чужой тип": "x = [1]\nx.append('a')",
    "деление на ноль": "z = 0\nprint(1 / z)",
    "смена типа": "x = 1\nx = 'a'",
    "нет переменной": "print(y)",
    "разные типы": "print(1 + 'a')",
    "нет return": "def f(a: int) -> int:\n    if a > 0:\n        return 1",
    "аргументы": "def f(a):\n    pass\nf(1, 2)",
}


def run_program(source, folder, compiler=None):
    """Собирает программу одним из компиляторов и возвращает, что она вывела."""
    program_file = folder / "p.swk"
    program_file.write_text(source, encoding="utf-8")
    if compiler:
        result = subprocess.run([str(compiler), "p.swk", "--c"], cwd=folder,
                                capture_output=True, encoding="utf-8")
        if result.returncode:
            return result.stdout.strip(), "не собрана"
        code = (folder / "p.c").read_text(encoding="utf-8")
    else:
        try:
            code = sweetkey.translate(source, folder)
        except sweetkey.SwkError as error:
            return f"///error/// {error}", "не собрана"
    result = subprocess.run([str(sweetkey.build(code, folder))],
                            capture_output=True, encoding="utf-8")
    return result.stdout + result.stderr, result.returncode


def bootstrap(temp):
    """Python -> swkc(1); swkc(1) -> swkc(2); код C на обоих шагах совпадает."""
    folder = Path(temp) / "swkc"
    folder.mkdir()
    for name in ("swkc.swk", "parser.swk", "lexer.swk"):
        text = (HERE / name).read_text(encoding="utf-8-sig")
        (folder / name).write_text(text, encoding="utf-8")
    (folder / "runtime.c").write_text(sweetkey.RUNTIME, encoding="utf-8")

    def compile_self(compiler):
        subprocess.run([str(compiler), "swkc.swk", "--c"], cwd=folder, check=True)
        return (folder / "swkc.c").read_text(encoding="utf-8")

    source = (folder / "swkc.swk").read_text(encoding="utf-8")
    zero = folder / "zero"
    zero.mkdir()
    first = sweetkey.build(sweetkey.translate(source, folder), zero)
    code_one = compile_self(first)
    one = folder / "one"
    one.mkdir()
    second = sweetkey.build(code_one, one)
    same = compile_self(second) == code_one
    print("Компилятор собирает сам себя: " + ("да, код совпал" if same else "НЕТ"))
    return second, 0 if same else 1


def check_compiler(temp):
    # Тесты проходит компилятор, собранный уже не Python-ом, а самим собой
    compiler, wrong = bootstrap(temp)
    total = len(PROGRAMS)
    failed = 0
    for number, (label, body) in enumerate(PROGRAMS.items()):
        work = Path(temp) / f"test{number}"
        work.mkdir()
        (work / "runtime.c").write_text(sweetkey.RUNTIME, encoding="utf-8")
        text = f"#p.swk\n{body}\n//end\n"
        want = run_program(text, work)
        got = run_program(text, work, compiler)
        if want != got:
            failed += 1
            print(f"РАЗНИЦА в программе «{label}»")
            print(f"  Python:   {want!r}\n  SweetKey: {got!r}")
    print(f"Компилятор: совпало {total - failed} из {total}")
    return wrong + failed


# ---------- Дерево Python-парсера в том же виде, что и у parser.swk ----------
def part(kind, value="", kids=(), line=0):
    return (kind, line, value, list(kids))


def group(items):
    return part("Block", kids=[tree(x) for x in items])


def tree(n):
    if n is None:
        return part("-")
    if n == "end":
        return part("End")
    k = n.kind

    def make(value="", kids=()):
        return part(k, value, kids, n.line)

    if k in ("Int", "Str"):
        return make(n.text)
    if k == "Float":
        return make(n.value)
    if k == "Bool":
        return make("true" if n.value else "false")
    if k in ("None", "Pass"):
        return make()
    if k == "List":
        return make(kids=map(tree, n.items))
    if k == "Name":
        return make(n.id)
    if k in ("Kw", "Field"):
        return make(n.name, [tree(n.value if k == "Kw" else n.obj)])
    if k == "Unary":
        return make(n.op, [tree(n.operand)])
    if k == "Binary":
        return make(n.op, [tree(n.left), tree(n.right)])
    if k == "Cast":
        return make(n.to, [tree(n.value)])
    if k == "Call":
        return make(n.name, map(tree, n.args))
    if k == "Method":
        return make(n.name, [tree(n.obj), *map(tree, n.args)])
    if k == "Index":
        return make(kids=[tree(n.obj), tree(n.index)])
    if k == "Slice":
        return make(kids=[tree(n.obj), tree(n.start), tree(n.stop)])
    if k == "DocPrint":
        return make(f"{n.alias}:{n.what}", [tree(n.first), tree(n.last)])
    if k == "Return":
        return make(kids=[tree(n.value)])
    if k == "Global":
        return make(f"{n.name}:{n.declared or ''}", [tree(n.value)])
    if k == "Jump":
        return make(f"{n.action}:{n.label or ''}")
    if k == "Assign":
        return make(n.op, [tree(n.target), tree(n.value),
                           part("Type", n.declared or "")])
    if k == "ExprStmt":
        return make(kids=[tree(n.expr)])
    if k == "If":
        return make(kids=[tree(n.cond), group(n.body), group(n.orelse)])
    if k == "While":
        return make(n.name or "", [tree(n.cond), group(n.body)])
    if k == "Range":
        return make(f"{n.var}:{n.name or ''}", [group(n.args), group(n.body)])
    if k == "For":
        return make(f"{n.var}:{n.name or ''}", [tree(n.iterable), group(n.body)])
    if k == "Doc":
        return make(f"{n.mode}:{n.alias}", [group(n.args), group(n.body)])
    if k == "Edit":
        span = part("-")
        if n.span:
            first, last = n.span
            span = part("Span", kids=[tree(first),
                                      tree(last) if last else part("End")])
        return make(f"{n.command}:{n.alias}",
                    [group(n.args), tree(n.at), span])
    raise ValueError(k)


def program(functions, structs, main):
    def params(pairs):
        return [part("Param", f"{a}:{b or ''}") for a, b in pairs]

    fs = [part("Function", name, [part("Params", kids=params(f.params)),
                                  part("Type", f.returns or ""),
                                  group(f.body)], f.line)
          for name, f in functions.items()]
    ss = [part("Struct", name, params(s.fields), s.line)
          for name, s in structs.items()]
    return part("Program", kids=[part("Block", kids=fs),
                                 part("Block", kids=ss), group(main)])


def flatten(node, depth=0):
    kind, line, value, kids = node
    yield f"{depth} {kind} {line} {value}"
    for kid in kids:
        yield from flatten(kid, depth + 1)


def expected_tokens(source):
    return [f"{t.line} {t.kind} {t.value}" for t in sweetkey.tokenize(source)]


def expected_tree(source):
    parser = sweetkey.Parser(sweetkey.tokenize(source))
    return list(flatten(program(*parser.parse())))


def check(exe, expected, label, path):
    try:
        want = expected(path.read_text(encoding="utf-8-sig"))
    except sweetkey.SwkError as error:
        want = [f"///error/// {error}"]
    got = subprocess.run([str(exe), str(path)], capture_output=True,
                         encoding="utf-8").stdout.splitlines()
    if got == want:
        return True
    print(f"РАЗНИЦА {label}")
    for i in range(max(len(got), len(want))):
        a = want[i] if i < len(want) else "<нет>"
        b = got[i] if i < len(got) else "<нет>"
        if a != b:
            print(f"  Python:   {a!r}\n  SweetKey: {b!r}")
            break
    return False


def main():
    failed = 0
    parts = [("Лексер", "lexer.swk", expected_tokens),
             ("Парсер", "parser.swk", expected_tree)]
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp:
        cases = [(p.name, p) for p in sorted(HERE.glob("*.swk"))]
        for number, body in enumerate(BAD, start=1):
            path = Path(temp) / f"bad{number}.swk"
            path.write_text(f"#bad.swk\n{body}\n//end\n", encoding="utf-8")
            cases.append((f"ошибка №{number}", path))

        for title, filename, expected in parts:
            folder = Path(temp) / Path(filename).stem
            folder.mkdir()
            source = (HERE / filename).read_text(encoding="utf-8-sig")
            exe = sweetkey.build(sweetkey.translate(source, HERE), folder)
            wrong = sum(not check(exe, expected, label, path)
                        for label, path in cases)
            print(f"{title}: совпало {len(cases) - wrong} из {len(cases)}")
            failed += wrong
        failed += check_compiler(temp)
    print("Всё совпадает" if not failed else f"Расхождений: {failed}")


if __name__ == "__main__":
    main()
