"""SweetKey, этап 7: компилятор .swk -> C -> программа.

Использование:
    python sweetkey.py программа.swk [аргументы]   запустить
    python sweetkey.py программа.swk --exe    сохранить только программу
"""
import importlib.util
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


class SwkError(Exception):
    def __init__(self, message, line=None):
        super().__init__(f"строка {line}: {message}" if line else message)


# ====================================================================
# 1. Лексер
# ====================================================================
TOKEN_RE = re.compile(r"""
    (?P<SKIP>[ ]+|\#.*)
  | (?P<FLOAT>\d+\.\d+)
  | (?P<INT>0x[0-9A-Fa-f]+|\d+)
  | (?P<NAME>[^\W\d]\w*)
  | (?P<STRING>'(?:\\.|[^'\\])*'|"(?:\\.|[^"\\])*")
  | (?P<OP>->|==|!=|<=|>=|\+=|-=|\*=|/=|%=|<<|>>|[-+*/%=<>()\[\]{}:,.&|^~])
""", re.VERBOSE)

DOCSTRING_RE = re.compile(r"(?m)^[ \t]*'''[\s\S]*?'''[ \t]*(?:#.*)?$")

SUPPORTED_MODULES = {"print", "func", "use", "var", "logic", "loop", "input",
                     "text", "sys", "keyboard", "redaction", "memory", "vga",
                     "ports", "math", "idt"}


class Token:
    def __init__(self, kind, value, line):
        self.kind, self.value, self.line = kind, value, line


def tokenize(source):
    lines = source.splitlines()
    first = next((l.strip() for l in lines if l.strip()), "")
    if not (first.startswith("#") and first.endswith(".swk")):
        raise SwkError("файл должен начинаться с заголовка #имя_файла.swk", 1)

    # Блоки описаний '''...''' заменяем пустыми строками, чтобы не сбить номера
    source = DOCSTRING_RE.sub(lambda m: "\n" * m.group().count("\n"), source)

    tokens, indents, depth = [], [0], 0
    number, ended = 0, False
    for number, line in enumerate(source.splitlines(), start=1):
        text = line.strip()
        if depth == 0:
            if re.match(r"//end\b", text):
                ended = True
                break
            if not text or text.startswith(("#", "///", "//close", "/#")):
                continue
            module = re.match(r"/(\w+)\s*(#.*)?$", text)
            if module:
                name = module.group(1)
                if name not in SUPPORTED_MODULES:
                    raise SwkError(f"неизвестный модуль /{name}", number)
                continue
            body = line.lstrip(" ")
            if body.startswith("\t"):
                raise SwkError("используйте пробелы, а не табы", number)
            width = len(line) - len(body)
            if width > indents[-1]:
                indents.append(width)
                tokens.append(Token("INDENT", "", number))
            while width < indents[-1]:
                indents.pop()
                tokens.append(Token("DEDENT", "", number))
            if width != indents[-1]:
                raise SwkError("неверный отступ", number)

        pos = len(line) - len(line.lstrip(" "))
        while pos < len(line):
            match = TOKEN_RE.match(line, pos)
            if not match:
                raise SwkError(f"непонятный символ {line[pos]!r}", number)
            pos = match.end()
            kind, value = match.lastgroup, match.group()
            if kind == "SKIP":
                continue
            if value in ("(", "[", "{"):
                depth += 1
            elif value in (")", "]", "}"):
                depth -= 1
            tokens.append(Token(kind, value, number))
        if depth == 0:
            tokens.append(Token("NEWLINE", "", number))

    if depth:
        raise SwkError("не закрыта скобка", number)
    if not ended:
        raise SwkError("файл должен заканчиваться строкой //end", number)
    tokens += [Token("DEDENT", "", number) for _ in indents[1:]]
    tokens.append(Token("EOF", "", number))
    return tokens


# ====================================================================
# 2. Парсер
# ====================================================================
class Node:
    def __init__(self, kind, line, **fields):
        self.kind, self.line = kind, line
        self.__dict__.update(fields)


RESERVED = {"func", "def", "return", "if", "elif", "else", "while", "for",
            "in", "as", "and", "or", "not", "true", "false", "none", "pass",
            "loop", "var", "struct"}

LEVELS = [("or",), ("and",), ("==", "!=", "<", ">", "<=", ">=", "in"),
          ("|",), ("^",), ("&",), ("<<", ">>"), ("+", "-"), ("*", "/", "%")]
COMPARISON = 2


def unescape(literal):
    table = {"n": "\n", "t": "\t", "r": "\r"}
    return re.sub(r"\\(.)", lambda m: table.get(m.group(1), m.group(1)),
                  literal[1:-1])


BUILTINS = {"print", "input", "str", "int", "float", "range", "len", "ord",
            "chr", "hlt", "volatile_read", "volatile_write"}
EDITS = ("add", "remove", "replace", "rename", "save")


class Parser:
    def __init__(self, tokens):
        self.tokens, self.pos = tokens, 0
        self.functions, self.structs = {}, {}
        self.docs = []               # открытые (имя, режим)
        self.uses = []               # файлы из use(файл.swk)

    @property
    def cur(self):
        return self.tokens[self.pos]

    def is_(self, *values):
        return self.cur.kind in ("OP", "NAME") and self.cur.value in values

    def advance(self):
        token = self.cur
        self.pos += 1
        return token

    def accept(self, value):
        if self.is_(value):
            return self.advance()
        return None

    def error(self, message):
        found = self.cur.value or self.cur.kind
        raise SwkError(f"{message}, а найдено {found!r}", self.cur.line)

    def expect(self, value):
        if not self.is_(value):
            self.error(f"ожидалось {value!r}")
        return self.advance()

    def expect_kind(self, kind):
        if self.cur.kind != kind:
            self.error(f"ожидалось {kind}")
        return self.advance()

    def identifier(self):
        if self.cur.kind != "NAME" or self.cur.value in RESERVED:
            self.error("ожидалось имя")
        return self.advance().value

    # ---------- Инструкции ----------
    def parse(self):
        main = []
        while self.cur.kind != "EOF":
            if self.is_("func", "def"):
                self.function()
            elif self.is_("struct"):
                self.struct()
            else:
                main.append(self.statement())
        return self.functions, self.structs, main

    def type_name(self):
        name = self.identifier()
        if name == "list":
            self.expect("[")
            name = f"list[{self.type_name()}]"
            self.expect("]")
        return name

    def struct(self):
        line = self.advance().line
        name = self.identifier()
        self.expect(":")
        self.expect_kind("NEWLINE")
        self.expect_kind("INDENT")
        fields = []
        while self.cur.kind != "DEDENT":
            field = self.identifier()
            self.expect(":")
            fields.append((field, self.type_name()))
            self.expect_kind("NEWLINE")
        self.advance()
        if (name in self.structs or name in self.functions or name in BUILTINS
                or name in C_TYPES or name == "list"):
            raise SwkError(f"имя {name!r} уже занято", line)
        if len({f for f, _ in fields}) != len(fields):
            raise SwkError(f"повторяющиеся поля в {name!r}", line)
        self.structs[name] = Node("Struct", line, fields=fields)

    def function(self):
        start = self.advance()
        if start.value == "func":
            self.expect("name")
            self.expect("=")
            name = unescape(self.expect_kind("STRING").value)
            if not name.isidentifier():
                raise SwkError(f"недопустимое имя функции {name!r}", start.line)
        else:
            name = self.identifier()
        self.expect("(")
        params = []
        while not self.is_(")"):
            param = self.identifier()
            if not (param == "self" and not params):
                declared = self.type_name() if self.accept(":") else None
                params.append((param, declared))
            if not self.accept(","):
                break
        self.expect(")")
        returns = None
        if self.accept("->"):
            returns = self.type_name()
        body = self.block()
        if name in self.functions or name in self.structs or name in BUILTINS:
            raise SwkError(f"имя функции {name!r} уже занято", start.line)
        self.functions[name] = Node("Function", start.line, name=name,
                                    params=params, returns=returns, body=body)

    def block(self):
        self.expect(":")
        self.expect_kind("NEWLINE")
        self.expect_kind("INDENT")
        body = []
        while self.cur.kind != "DEDENT":
            body.append(self.statement())
        self.advance()
        return body

    def loop_name(self):
        if self.accept("name"):
            self.expect("=")
            return unescape(self.expect_kind("STRING").value)
        return None

    def statement(self):
        line = self.cur.line
        if self.accept("if"):
            return self.if_(line)
        if self.accept("while"):
            cond = self.expr()
            name = self.loop_name()
            return Node("While", line, cond=cond, name=name, body=self.block())
        if self.accept("for"):
            var = self.identifier()
            self.expect("in")
            if self.is_("range") and self.tokens[self.pos + 1].value == "(":
                self.pos += 2
                args = self.arguments()
                if not 1 <= len(args) <= 3:
                    raise SwkError("range принимает от 1 до 3 чисел", line)
                name = self.loop_name()
                return Node("Range", line, var=var, args=args, name=name,
                            body=self.block())
            iterable = self.expr()
            name = self.loop_name()
            return Node("For", line, var=var, iterable=iterable, name=name,
                        body=self.block())
        if self.is_("loop") and self.tokens[self.pos + 1].value != ".":
            self.advance()
            name = self.loop_name()
            return Node("While", line, cond=Node("Bool", line, value=True),
                        name=name, body=self.block())
        if self.is_("func", "def"):
            self.error("функции объявляются только на верхнем уровне")

        if (self.is_("text") and self.tokens[self.pos + 1].value == "."
                and self.tokens[self.pos + 2].value in ("open", "redaction")):
            return self.document(line)
        if (self.docs and self.docs[-1][1] == "redaction" and self.is_(*EDITS)
                and self.tokens[self.pos + 1].value in (".", "(")):
            node = self.edit(line)
            self.expect_kind("NEWLINE")
            return node

        if self.accept("pass"):
            node = Node("Pass", line)
        elif self.accept("return"):
            value = None if self.cur.kind == "NEWLINE" else self.expr()
            node = Node("Return", line, value=value)
        elif self.accept("var"):
            self.expect(".")
            self.expect("global")
            name = self.identifier()
            declared = self.type_name() if self.accept(":") else None
            self.expect("=")
            node = Node("Global", line, name=name, declared=declared,
                        value=self.expr())
        elif self.accept("loop"):
            self.expect(".")
            action = self.advance().value
            if action not in ("break", "continue"):
                raise SwkError(f"loop.{action} пока не поддерживается", line)
            self.expect("(")
            label = None
            if self.cur.kind == "STRING":
                label = unescape(self.advance().value)
            self.expect(")")
            node = Node("Jump", line, action=action, label=label)
        else:
            node = self.simple(line)
        self.expect_kind("NEWLINE")
        return node

    def document(self, line):
        self.pos += 2                                   # text .
        mode = self.advance().value
        self.expect("(")
        args = self.arguments()
        self.expect("as")
        alias = self.identifier()
        self.docs.append((alias, mode))
        body = self.block()
        self.docs.pop()
        return Node("Doc", line, mode=mode, args=args, alias=alias, body=body)

    def line_range(self):
        first = self.expr()
        self.expect("to")
        last = None if self.accept("end") else self.expr()
        return first, last

    def edit(self, line):
        command = self.advance().value
        if self.accept("."):
            command += "." + self.expect_kind("NAME").value
        self.expect("(")
        node = Node("Edit", line, command=command, alias=self.docs[-1][0],
                    args=[], at=None, span=None)
        if command == "add.text":
            node.args = [self.expr()]
            if self.accept(","):
                self.expect("line")
                node.at = "end" if self.accept("end") else self.expr()
            self.expect(")")
        elif command == "remove.line" and self.accept("for"):
            node.span = self.line_range()
            self.expect(")")
        elif command in ("remove.text", "remove.file"):
            self.accept(self.docs[-1][0])
            self.expect(")")
        else:
            node.args = self.arguments()
        return node

    def doc_print(self, line):
        alias = self.advance().value
        what, first, last = "all", None, None
        if self.accept(","):
            if self.accept("for"):
                what, (first, last) = "range", self.line_range()
            elif self.accept("line"):
                what, first = "line", self.expr()
            else:
                what = self.identifier()
        self.expect(")")
        return Node("DocPrint", line, alias=alias, what=what, first=first,
                    last=last)

    def if_(self, line):
        cond, body = self.expr(), self.block()
        orelse = []
        if self.is_("elif"):
            elif_line = self.advance().line
            orelse = [self.if_(elif_line)]
        elif self.accept("else"):
            orelse = self.block()
        return Node("If", line, cond=cond, body=body, orelse=orelse)

    def simple(self, line):
        target = self.expr()
        declared = None
        if self.accept(":"):
            if target.kind != "Name":
                raise SwkError("тип можно указать только у переменной", line)
            declared = self.type_name()
            if not self.is_("="):
                self.error("ожидалось '='")
        if self.is_("=", "+=", "-=", "*=", "/=", "%="):
            if target.kind not in ("Name", "Index", "Field"):
                raise SwkError("этому выражению нельзя присвоить значение", line)
            op = self.advance().value[:-1]
            return Node("Assign", line, target=target, value=self.expr(),
                        declared=declared, op=op)
        if target.kind not in ("Call", "Method", "DocPrint"):
            raise SwkError("это выражение ничего не делает", line)
        return Node("ExprStmt", line, expr=target)

    # ---------- Выражения ----------
    def expr(self, level=0):
        if level == len(LEVELS):
            return self.cast()
        line = self.cur.line
        if level == COMPARISON and self.accept("not"):
            return Node("Unary", line, op="not", operand=self.expr(level))
        left = self.expr(level + 1)
        while self.is_(*LEVELS[level]) or (level == COMPARISON
                                           and self.not_in()):
            op = self.advance().value
            if op == "not":
                self.advance()
                op = "not in"
            left = Node("Binary", line, op=op, left=left,
                        right=self.expr(level + 1))
            if level == COMPARISON and (self.is_(*LEVELS[level]) or self.not_in()):
                self.error("цепочки сравнений не поддерживаются")
        return left

    def not_in(self):
        return self.is_("not") and self.tokens[self.pos + 1].value == "in"

    def cast(self):
        node = self.unary()
        while self.accept("as"):
            node = Node("Cast", node.line, value=node, to=self.identifier())
        return node

    def unary(self):
        if self.is_("-", "~"):
            token = self.advance()
            return Node("Unary", token.line, op=token.value,
                        operand=self.unary())
        return self.postfix()

    def arguments(self, end=")"):
        args = []
        while not self.is_(end):
            if self.cur.kind == "NAME" and self.tokens[self.pos + 1].value == "=":
                key, line = self.advance().value, self.advance().line
                args.append(Node("Kw", line, name=key, value=self.expr()))
            else:
                args.append(self.expr())
            if not self.accept(","):
                break
        self.expect(end)
        return args

    def postfix(self):
        node = self.atom()
        while True:
            line = self.cur.line
            if self.accept("."):
                name = self.expect_kind("NAME").value
                if self.accept("("):
                    node = Node("Method", line, obj=node, name=name,
                                args=self.arguments())
                else:
                    node = Node("Field", line, obj=node, name=name)
            elif self.accept("["):
                start = None if self.is_(":") else self.expr()
                if self.accept(":"):
                    stop = None if self.is_("]") else self.expr()
                    node = Node("Slice", line, obj=node, start=start, stop=stop)
                elif start is None:
                    self.error("ожидался индекс")
                else:
                    node = Node("Index", line, obj=node, index=start)
                self.expect("]")
            else:
                return node

    def atom(self):
        token = self.cur
        line = token.line
        if token.kind == "INT":
            self.advance()
            base = 16 if token.value.startswith("0x") else 10
            return Node("Int", line, value=int(token.value, base),
                        text=token.value)
        if token.kind == "FLOAT":
            self.advance()
            return Node("Float", line, value=token.value)
        if token.kind == "STRING":
            self.advance()
            return Node("Str", line, value=unescape(token.value),
                        text=token.value)
        if self.is_("true", "false"):
            return Node("Bool", line, value=self.advance().value == "true")
        if self.accept("none"):
            return Node("None", line)
        if self.accept("("):
            node = self.expr()
            self.expect(")")
            return node
        if self.accept("["):
            return Node("List", line, items=self.arguments("]"))
        if token.kind != "NAME" or (token.value in RESERVED
                                    and token.value != "loop"):
            self.error("ожидалось выражение")
        name = self.advance().value
        if name == "use" and self.accept("("):
            file = self.identifier()
            self.expect(".")
            self.expect("swk")
            self.expect(")")
            self.expect(".")
            name = self.identifier()
            self.expect("(")
            self.uses.append(f"{file}.swk")
            return Node("Call", line, name=name, args=self.arguments())
        # logic.and(), print.line(), use.имя() — это не методы значений
        if name in ("use", "logic", "print", "loop") and self.accept("."):
            part = self.expect_kind("NAME").value
            name = part if name == "use" else f"{name}.{part}"
            self.expect("(")
            return Node("Call", line, name=name, args=self.arguments())
        if self.accept("("):
            if name == "print" and self.cur.value in [a for a, _ in self.docs]:
                return self.doc_print(line)
            return Node("Call", line, name=name, args=self.arguments())
        return Node("Name", line, id=name)


# ====================================================================
# 3. Проверка типов и генерация C
# ====================================================================
INTS = {"int": (-2**63, 2**63 - 1, "int64_t")}
for bits in (8, 16, 32, 64):
    INTS[f"i{bits}"] = (-2**(bits - 1), 2**(bits - 1) - 1, f"int{bits}_t")
    INTS[f"u{bits}"] = (0, 2**bits - 1, f"uint{bits}_t")

C_TYPES = {name: info[2] for name, info in INTS.items()}
C_TYPES.update({"float": "double", "bool": "bool", "str": "const char *",
                "void": "void"})


class Value:
    """Результат выражения: код на C, тип и значение, если это константа."""
    def __init__(self, code, type_, const=None, items=None):
        self.code, self.type, self.const = code, type_, const
        self.items = items          # элементы литерала [..]
        self.impure = False         # есть ли внутри вызовы с эффектами


def c_string(text):
    for old, new in (("\\", "\\\\"), ('"', '\\"'), ("\n", "\\n"),
                     ("\t", "\\t"), ("\r", "\\r"), ("?", "\\?")):
        text = text.replace(old, new)
    return f'"{text}"'


def constant(value, type_="int"):
    if value == -2**63:
        return Value("INT64_MIN", type_, value)
    suffix = "ULL" if value >= 2**63 else "LL"
    return Value(f"{value}{suffix}", type_, value)


def is_list(t):
    return t.startswith("list[")


def elem(t):
    return t[5:-1]


class Context:
    def __init__(self, returns=None, is_main=False):
        self.env, self.locals = {}, {}
        self.loops = []              # (имя, номер) открытых циклов
        self.returns, self.is_main = returns, is_main
        self.info = None
        self.docs = {}


class Compiler:
    def __init__(self, functions, structs, main):
        self.functions, self.structs, self.main = functions, structs, main
        self.instances = {}          # (имя, типы аргументов) -> описание
        self.globals = {}
        self.counter = 0
        self.effects = 0
        self.ctx = None

    # ---------- Типы ----------
    def check_type(self, name, line):
        if is_list(name):
            self.check_type(elem(name), line)
        elif name == "void" or (name not in C_TYPES and name not in self.structs):
            raise SwkError(f"неизвестный тип {name!r}", line)
        return name

    def ctype(self, t):
        if t in C_TYPES:
            return C_TYPES[t]
        return "SkList *" if is_list(t) else f"struct s_{t} *"

    def temp(self, prefix="t"):
        self.counter += 1
        return f"{prefix}_{self.counter}"

    def ordered(self, values, codes, types, build):
        """C не обещает порядок вычисления аргументов, а SweetKey обещает."""
        if len(codes) < 2 or not any(v.impure for v in values):
            return build(codes)
        names = [self.temp() for _ in codes]
        setup = "".join(f"{self.ctype(t)} {n} = {c}; "
                        for n, t, c in zip(names, types, codes))
        return f"({{ {setup}{build(names)}; }})"

    def known(self, v, line):
        if v.type in ("list[?]", "none"):
            raise SwkError("тип неизвестен: укажите его, например "
                           "x: list[int] = []", line)
        return v

    def coerce(self, value, target, line, what):
        if value.items is not None and is_list(target):
            return self.make_list(elem(target), value.items, line)
        if value.type == target and target != "void":
            return value.code
        if value.type == "none" and target in self.structs:
            return "NULL"
        if value.const is not None and target in INTS:
            low, high, _ = INTS[target]
            if not low <= value.const <= high:
                raise SwkError(f"{what}: {value.const} не помещается в {target}",
                               line)
            return value.code
        if value.const is not None and target == "float":
            return value.code
        raise SwkError(f"{what}: нужен тип {target}, а получен {value.type}. "
                       "Тип переменной не меняется, для чисел есть 'as'", line)

    def make_list(self, item_type, items, line):
        name, ct = self.temp("l"), self.ctype(item_type)
        out = f"({{ SkList *{name} = sk_list_new(sizeof({ct})); "
        for item in items:
            code = self.coerce(item, item_type, line, "элемент списка")
            out += f"sk_push({name}, &({ct}){{{code}}}); "
        return out + f"{name}; }})"

    # ---------- Выражения ----------
    def expr(self, e):
        before = self.effects
        value = getattr(self, "expr_" + e.kind.lower())(e)
        value.impure = self.effects > before
        return value

    def expr_int(self, e):
        if e.value >= 2**64:
            raise SwkError("слишком большое число", e.line)
        return constant(e.value, "u64" if e.value >= 2**63 else "int")

    def expr_float(self, e):
        return Value(e.value, "float")

    def expr_str(self, e):
        return Value(c_string(e.value), "str")

    def expr_bool(self, e):
        return Value("true" if e.value else "false", "bool")

    def expr_none(self, e):
        return Value("NULL", "none")

    def expr_list(self, e):
        items = [self.expr(x) for x in e.items]
        item_type = next((i.type for i in items if i.type != "none"), "none")
        if item_type in ("none", "void", "list[?]"):
            return Value(None, "list[?]", items=items)
        return Value(self.make_list(item_type, items, e.line),
                     f"list[{item_type}]", items=items)

    def expr_kw(self, e):
        raise SwkError(f"здесь нельзя использовать именованный аргумент "
                       f"{e.name!r}", e.line)

    def expr_name(self, e):
        if e.id in self.ctx.env:
            return Value(f"u_{e.id}", self.ctx.env[e.id])
        if e.id in self.globals:
            return Value(f"g_{e.id}", self.globals[e.id])
        raise SwkError(f"переменная {e.id!r} не определена", e.line)

    def field_pointer(self, e):
        obj = self.expr(e.obj)
        if obj.type not in self.structs:
            raise SwkError(f"у типа {obj.type} нет полей", e.line)
        fields = dict(self.structs[obj.type].fields)
        if e.name not in fields:
            raise SwkError(f"в {obj.type} нет поля {e.name!r}", e.line)
        code = (f"&((struct s_{obj.type} *)sk_ref({obj.code}, {e.line}))"
                f"->m_{e.name}")
        return code, fields[e.name]

    def expr_field(self, e):
        pointer, type_ = self.field_pointer(e)
        return Value(f"(*{pointer})", type_)

    def integer(self, e, line):
        v = self.expr(e)
        if v.type not in INTS:
            raise SwkError(f"нужно целое число, а получен {v.type}", line)
        return v

    def index_pointer(self, e, obj, index):
        item = elem(obj.type)
        ct = self.ctype(item)
        return self.ordered(
            [obj, index], [obj.code, index.code], [obj.type, index.type],
            lambda c: f"({ct} *)sk_at({c[0]}, {c[1]}, {e.line})"), item

    def expr_index(self, e):
        obj = self.known(self.expr(e.obj), e.line)
        index = self.integer(e.index, e.line)
        if obj.type == "str":
            code = self.ordered(
                [obj, index], [obj.code, index.code], ["str", index.type],
                lambda c: f"sk_char_at({c[0]}, {c[1]}, {e.line})")
            return Value(code, "str")
        if not is_list(obj.type):
            raise SwkError(f"у типа {obj.type} нет индексов", e.line)
        pointer, item = self.index_pointer(e, obj, index)
        return Value(f"(*{pointer})", item)

    def expr_slice(self, e):
        obj = self.known(self.expr(e.obj), e.line)
        if obj.type != "str" and not is_list(obj.type):
            raise SwkError(f"у типа {obj.type} нет срезов", e.line)
        start = self.integer(e.start, e.line) if e.start else constant(0)
        stop = (self.integer(e.stop, e.line) if e.stop
                else Value("INT64_MAX", "int"))
        function = "sk_str_slice" if obj.type == "str" else "sk_list_slice"
        code = self.ordered(
            [obj, start, stop], [obj.code, start.code, stop.code],
            [obj.type, start.type, stop.type],
            lambda c: f"{function}({', '.join(c)})")
        return Value(code, obj.type)

    def expr_unary(self, e):
        v = self.expr(e.operand)
        if e.op == "not":
            return Value(f"(!{self.coerce(v, 'bool', e.line, 'not')})", "bool")
        if v.type == "float" and e.op == "-":
            return Value(f"(-{v.code})", "float")
        if v.type not in INTS:
            raise SwkError(f"оператор {e.op!r} нельзя применить к {v.type}",
                           e.line)
        if v.const is not None:
            result = -v.const if e.op == "-" else ~v.const
            if -2**63 <= result < 2**63:
                return constant(result)
        return Value(f"(({C_TYPES[v.type]})({e.op}{v.code}))", v.type)

    def expr_cast(self, e):
        v = self.expr(e.value)
        to = self.check_type(e.to, e.line)
        numeric = set(INTS) | {"float", "bool"}
        if v.type not in numeric or to not in numeric:
            raise SwkError(f"нельзя привести {v.type} к {to} через 'as'", e.line)
        return Value(f"(({C_TYPES[to]}){v.code})", to)

    def expr_binary(self, e):
        return self.binary(e.op, self.expr(e.left), self.expr(e.right), e.line)

    def contains(self, a, b, line):
        self.known(b, line)
        if b.type == "str":
            needle = self.coerce(a, "str", line, "in")
            return self.ordered([a, b], [needle, b.code], ["str", "str"],
                                lambda c: f"(strstr({c[1]}, {c[0]}) != NULL)")
        if not is_list(b.type):
            raise SwkError("'in' работает со строками и списками", line)
        item = elem(b.type)
        needle = self.coerce(a, item, line, "in")
        ct, n, h, f, i = (self.ctype(item), self.temp(), self.temp(),
                          self.temp(), self.temp())
        current = f"(({ct} *){h}->data)[{i}]"
        if item == "str":
            same = f"strcmp({current}, {n}) == 0"
        elif item in C_TYPES:
            same = f"{current} == {n}"
        else:
            raise SwkError(f"'in' не работает со списком {item}", line)
        return (f"({{ {ct} {n} = {needle}; SkList *{h} = {b.code}; "
                f"bool {f} = false; for (int64_t {i} = 0; {i} < {h}->len; {i}++)"
                f" if ({same}) {{ {f} = true; break; }} {f}; }})")

    def binary(self, op, a, b, line):
        what = f"оператор {op!r}"
        if op in ("and", "or"):
            left = self.coerce(a, "bool", line, what)
            right = self.coerce(b, "bool", line, what)
            c_op = "&&" if op == "and" else "||"
            return Value(f"({left} {c_op} {right})", "bool")
        if op in ("in", "not in"):
            code = self.contains(a, b, line)
            return Value(f"(!{code})" if op == "not in" else code, "bool")

        if op in ("==", "!="):
            if a.type == "str" and b.const == 0:
                b = Value('""', "str")
            elif b.type == "str" and a.const == 0:
                a = Value('""', "str")
        if a.type == b.type:
            type_ = a.type
        elif b.type == "none" and a.type in self.structs:
            type_ = a.type
        elif a.type == "none" and b.type in self.structs:
            type_ = b.type
        elif b.const is not None and (a.type in INTS or a.type == "float"):
            type_ = a.type
        elif a.const is not None and (b.type in INTS or b.type == "float"):
            type_ = b.type
        else:
            raise SwkError(f"{what}: разные типы {a.type} и {b.type}, "
                           "используйте 'as' или str()", line)
        left = self.coerce(a, type_, line, what)
        right = self.coerce(b, type_, line, what)
        numeric = type_ in INTS or type_ == "float"

        def make(fmt, result):
            code = self.ordered([a, b], [left, right], [type_, type_],
                                lambda c: fmt(c[0], c[1]))
            return Value(code, result)

        if op in ("==", "!="):
            if type_ == "str":
                return make(lambda x, y: f"(strcmp({x}, {y}) {op} 0)", "bool")
            if is_list(type_) or (type_ in self.structs
                                  and "none" not in (a.type, b.type)):
                raise SwkError("структуры можно сравнивать только с none, "
                               "списки пока не сравниваются", line)
            return make(lambda x, y: f"({x} {op} {y})", "bool")
        if op in ("<", ">", "<=", ">="):
            if not numeric:
                raise SwkError(f"{what} работает только с числами", line)
            return make(lambda x, y: f"({x} {op} {y})", "bool")
        if op == "+" and type_ == "str":
            return make(lambda x, y: f"sk_concat({x}, {y})", "str")
        if not numeric or (type_ == "float" and op not in ("+", "-", "*", "/")):
            raise SwkError(f"{what} нельзя применить к {type_}", line)

        # Две константы вычисляем сразу, чтобы работало x: u8 = 1 << 3
        if a.const is not None and b.const is not None:
            folds = {"+": lambda x, y: x + y, "-": lambda x, y: x - y,
                     "*": lambda x, y: x * y, "&": lambda x, y: x & y,
                     "|": lambda x, y: x | y, "^": lambda x, y: x ^ y}
            if op in folds:
                result = folds[op](a.const, b.const)
                if -2**63 <= result < 2**63:
                    return constant(result, type_)
        if op in ("/", "%") and type_ in INTS:
            right = f"({C_TYPES[type_]})sk_nonzero((int64_t){right})"
        return make(lambda x, y: f"(({C_TYPES[type_]})({x} {op} {y}))", type_)

    def printable(self, t):
        return t in C_TYPES and t != "void"

    def expr_call(self, e):
        name, line = e.name, e.line
        args = [self.expr(a) for a in e.args]
        if name in ("hlt", "print.clear", "volatile_read", "volatile_write"):
            want, result, template = {
                "hlt": ([], "void", "sk_hlt()"),
                "print.clear": ([], "void", "sk_vga_clear()"),
                "volatile_read": (["u64"], "u8", "(*sk_address({0}, {line}))"),
                "volatile_write": (["u64", "u8"], "void",
                                   "(*sk_address({0}, {line}) = {1})"),
            }[name]
            return self.library(name, args, want, result, template, line)

        def one():
            if len(args) != 1 or args[0].type == "void":
                raise SwkError(f"{name} принимает одно значение", line)
            return args[0]

        if name == "print":
            v = one()
            if v.type == "bool":
                return Value(f'puts({v.code} ? "true" : "false")', "void")
            return Value(f"puts({self.to_str(v, line)})", "void")
        if name == "print.line":
            return Value(f'puts("{"-" * 40}")', "void")
        if name == "input":
            self.effects += 1
            prompt = '""'
            if args:
                prompt = self.coerce(one(), "str", line, "input")
            return Value(f"sk_input({prompt})", "str")
        if name == "str":
            return Value(self.to_str(one(), line), "str")
        if name in ("int", "float"):
            v = one()
            if v.type == "str":
                return Value(f"sk_to_{name}({v.code})", name)
            if not self.printable(v.type):
                raise SwkError(f"{name}() не принимает {v.type}", line)
            return Value(f"(({C_TYPES[name]}){v.code})", name,
                         v.const if name == "int" else None)
        if name == "len":
            v = self.known(one(), line)
            if v.type == "str":
                return Value(f"sk_len({v.code})", "int")
            if is_list(v.type):
                return Value(f"({v.code})->len", "int")
            raise SwkError("len() работает со строками и списками", line)
        if name == "ord":
            code = self.coerce(one(), "str", line, "ord")
            return Value(f"sk_ord({code}, {line})", "int")
        if name == "chr":
            v = one()
            if v.type not in INTS:
                raise SwkError("chr() принимает целое число", line)
            return Value(f"sk_chr({v.code}, {line})", "str")
        if name in ("logic.and", "logic.or"):
            if len(args) != 2:
                raise SwkError(f"{name} принимает два значения", line)
            return self.binary(name[6:], args[0], args[1], line)
        if name == "logic.not":
            return Value(f"(!{self.coerce(one(), 'bool', line, name)})", "bool")
        if name in self.structs:
            fields = self.structs[name].fields
            if len(args) != len(fields):
                raise SwkError(f"{name} ожидает значений: {len(fields)}", line)
            codes = [self.coerce(a, t, line, f"поле {f!r}")
                     for a, (f, t) in zip(args, fields)]
            code = self.ordered(args, codes, [t for _, t in fields],
                                lambda c: f"n_{name}({', '.join(c)})")
            return Value(code, name)
        if name not in self.functions:
            raise SwkError(f"функция {name!r} пока не поддерживается "
                           "или не объявлена", line)
        return self.user_call(self.functions[name], args, line)

    LIBS = ("text", "sys", "vga", "ports", "idt", "memory", "keyboard",
            "math", "input")

    TABLE = {
        "text.read": (["str"], "str", "sk_read({0}, {line})"),
        "text.write": (["str", "str"], "void", "sk_write({0}, {1}, {line})"),
        "text.exists": (["str"], "bool", "sk_exists({0})"),
        "text.create": (["str"], "void", "sk_create({0}, {line})"),
        "sys.args": ([], "list[str]", "sk_args()"),
        "sys.run": (["str"], "int", "sk_run({0})"),
        "sys.exit": (["int"], "void", "exit((int){0})"),
        "vga.print": (["str"], "void", "sk_vga_print({0})"),
        "vga.clear": ([], "void", "sk_vga_clear()"),
        "vga.scroll": ([], "void", "sk_vga_scroll()"),
        "vga.cursor": (["int", "int"], "void", "sk_vga_cursor({0}, {1})"),
        "keyboard.init": ([], "void", "sk_kb_init()"),
        "keyboard.read": ([], "str", "sk_kb_read()"),
        "keyboard.wait": ([], "str", "sk_kb_wait()"),
        "keyboard.buffer": ([], "str", "sk_kb_buffer()"),
        "keyboard.flush": ([], "void", "sk_kb_flush()"),
        "keyboard.pressed": (["str"], "bool", "sk_kb_pressed({0})"),
        "keyboard.set_layout": (["str"], "void", "(void)({0})"),
        "memory.init": ([], "void", "(void)0"),
        "memory.alloc": (["int"], "u64", "sk_mem_alloc({0}, {line})"),
        "memory.alloc_page": ([], "u64", "sk_mem_alloc(4096, {line})"),
        "memory.free_page": (["u64"], "void", "sk_mem_free({0}, {line})"),
        "memory.used": ([], "int", "sk_used"),
        "memory.available": ([], "int", "sk_mem_available()"),
        "memory.map": (["u64", "u64", "int"], "void",
                       "((void)({0}), (void)({1}), (void)({2}))"),
        "memory.unmap": (["u64"], "void", "(void)({0})"),
        "memory.file_size": (["str"], "int", "sk_file_size({0}, {line})"),
        "ports.outw": (["u16", "u16"], "void", "sk_outw({0}, {1})"),
        "ports.outl": (["u16", "u32"], "void", "sk_outl({0}, {1})"),
        "ports.inb": (["u16"], "u8", "sk_inb({0})"),
        "ports.inw": (["u16"], "u16", "sk_inw({0})"),
        "ports.inl": (["u16"], "u32", "sk_inl({0})"),
        "ports.wait": ([], "void", "(void)0"),
        "idt.init": ([], "void", "(void)0"),
        "idt.load": ([], "void", "(void)0"),
        "idt.enable": ([], "void", "(void)0"),
        "idt.disable": ([], "void", "(void)0"),
    }

    def is_system(self, obj):
        """vga.x(), text.x() и т. п., если это не имя переменной."""
        return (obj.kind == "Name" and obj.id in self.LIBS
                and obj.id not in self.ctx.env and obj.id not in self.globals)

    def library(self, name, args, types, result, template, line):
        if len(args) != len(types):
            raise SwkError(f"{name} ожидает значений: {len(types)}", line)
        codes = [self.coerce(a, t, line, name) for a, t in zip(args, types)]
        self.effects += 1
        code = self.ordered(args, codes, types,
                            lambda c: template.format(*c, line=line))
        return Value(code, result)

    def system_call(self, e):
        name, line = f"{e.obj.id}.{e.name}", e.line
        if name == "vga.set_color":
            colors = {}
            for position, a in enumerate(e.args):
                key = a.name if a.kind == "Kw" else ("fg", "bg")[position % 2]
                value = a.value if a.kind == "Kw" else a
                colors[key] = self.expr(value)
            if set(colors) != {"fg", "bg"}:
                raise SwkError("vga.set_color(fg=..., bg=...)", line)
            return self.library(name, [colors["fg"], colors["bg"]],
                                ["int", "int"], "void",
                                "sk_vga_color({0}, {1})", line)
        if name == "text.info":
            if (len(e.args) != 2 or e.args[1].kind != "Name"
                    or e.args[1].id != "size"):
                raise SwkError("пока есть только text.info(файл, size)", line)
            return self.library(name, [self.expr(e.args[0])], ["str"], "int",
                                "sk_file_size({0}, {line})", line)
        args = [self.expr(a) for a in e.args]
        if e.obj.id == "math":
            return self.math_call(e.name, args, line)
        if name == "memory.free":
            if args:
                return self.library(name, args, ["u64"], "void",
                                    "sk_mem_free({0}, {line})", line)
            name = "memory.available"
        if name == "ports.outb" and len(args) == 2:
            template = "sk_out({0}, (uint8_t){1})"
            kind = "u8"
            if args[1].type == "str":
                template, kind = "sk_out({0}, (uint8_t)({1})[0])", "str"
            return self.library(name, args, ["u16", kind], "void", template, line)
        if name in ("input.int", "input.char"):
            args = args or [Value('""', "str")]
            template, result = (("sk_to_int(sk_input({0}))", "int")
                                if name == "input.int" else
                                ("sk_str_slice(sk_input({0}), 0, 1)", "str"))
            return self.library(name, args, ["str"], result, template, line)
        if name not in self.TABLE:
            raise SwkError(f"{name} пока не реализован", line)
        types, result, template = self.TABLE[name]
        return self.library(name, args, types, result, template, line)

    def math_call(self, function, args, line):
        name = f"math.{function}"
        counts = {"abs": 1, "sqrt": 1, "sin": 1, "cos": 1, "round": 1,
                  "pow": 2, "random": 2, "max": len(args), "min": len(args)}
        if function not in counts:
            raise SwkError(f"{name} пока не реализован", line)
        if len(args) != counts[function] or not args:
            raise SwkError(f"{name}: неверное число значений", line)
        if any(a.type not in INTS and a.type != "float" for a in args):
            raise SwkError(f"{name} принимает числа", line)
        if function in ("sin", "cos"):
            return Value(f"{function}((double)({args[0].code}))", "float")
        if function == "round":
            return Value(f"((int64_t)llround((double)({args[0].code})))", "int")
        if function == "random":
            return self.library(name, args, ["int", "int"], "int",
                                "sk_random({0}, {1})", line)
        if any(a.type == "float" for a in args):
            type_ = "float"
        else:
            type_ = next((a.type for a in args if a.const is None), "int")
        ct = self.ctype(type_)
        if function in ("abs", "sqrt", "pow"):
            real = {"abs": "fabs({0})", "sqrt": "sqrt({0})",
                    "pow": "pow({0}, {1})"}
            whole = {"abs": "sk_abs({0})", "sqrt": "sk_isqrt({0})",
                     "pow": "sk_ipow({0}, {1})"}
            template = (real if type_ == "float" else whole)[function]
            value = self.library(name, args, [type_] * len(args), type_,
                                 template, line)
            value.code = f"(({ct}){value.code})"
            return value
        codes = [self.coerce(a, type_, line, name) for a in args]
        names = [self.temp() for _ in codes]
        out = "({ " + "".join(f"{ct} {n} = {c}; " for n, c in zip(names, codes))
        best, sign = self.temp(), ">" if function == "max" else "<"
        out += f"{ct} {best} = {names[0]}; "
        out += "".join(f"if ({n} {sign} {best}) {best} = {n}; "
                       for n in names[1:])
        return Value(out + f"{best}; }})", type_)

    # ---------- Документы ----------
    def stmt_doc(self, s, pad, depth):
        positional = [a for a in s.args if a.kind != "Kw"]
        for a in s.args:
            if a.kind == "Kw":
                if a.name not in ("encoding", "mode"):
                    raise SwkError(f"неизвестный параметр {a.name!r}", s.line)
                if a.name == "encoding" and getattr(a.value, "value", "") != "utf8":
                    raise SwkError("пока поддерживается только encoding='utf8'",
                                   s.line)
        if len(positional) != 1:
            raise SwkError("нужно имя файла", s.line)
        path = self.coerce(self.expr(positional[0]), "str", s.line, "имя файла")
        doc = self.temp("doc")
        outer = dict(self.ctx.docs)
        self.ctx.docs[s.alias] = doc
        body = self.block(s.body, depth + 1)
        self.ctx.docs = outer
        must = "true" if s.mode == "open" else "false"
        return (f"{pad}{{\n{pad}    SkDoc *{doc} = sk_doc({path}, {must}, "
                f"{s.line});\n{body}{pad}}}\n")

    def number(self, node, line, default="INT64_MAX"):
        if node is None or node == "end":
            return default
        return f"(int64_t){self.integer(node, line).code}"

    def expr_docprint(self, e):
        d = self.ctx.docs[e.alias]
        first = self.number(e.first, e.line, "1")
        last = first if e.what == "line" else self.number(e.last, e.line)
        codes = {"all": f"sk_doc_print({d}, 1, INT64_MAX)",
                 "range": f"sk_doc_print({d}, {first}, {last})",
                 "line": f"sk_doc_print({d}, {first}, {last})",
                 "lines": f'printf("%lld\\n", (long long){d}->lines->len)',
                 "size": f'printf("%lld\\n", (long long)strlen(sk_doc_text({d})))',
                 "name": f"puts({d}->path)",
                 "encoding": 'puts("utf8")'}
        if e.what not in codes:
            raise SwkError(f"print: неизвестный параметр {e.what!r}", e.line)
        self.effects += 1
        return Value(codes[e.what], "void")

    def stmt_edit(self, s, pad, depth):
        d, line = self.ctx.docs[s.alias], s.line
        command = s.command
        table = {
            "add.text": (["str"], "sk_doc_add({d}, {0}, {at})"),
            "add.line": (["str"], "sk_doc_add({d}, {0}, INT64_MAX)"),
            "add.file": (["str"], "sk_doc_add({d}, sk_read({0}, {line}), INT64_MAX)"),
            "remove.line": (["int"], "sk_doc_remove({d}, {0}, {0})"),
            "remove.text": ([], "{d}->lines->len = 0"),
            "remove.file": ([], "sk_doc_delete({d}, {line})"),
            "replace": (["str", "str"], "sk_doc_replace({d}, {0}, {1})"),
            "replace.line": (["int", "str"], "sk_doc_set({d}, {0}, {1}, {line})"),
            "rename": (["str"], "sk_doc_rename({d}, {0}, {line})"),
            "rename.ext": (["str"], "sk_doc_ext({d}, {0}, {line})"),
            "save": ([], "sk_doc_save({d}, {d}->path, {line})"),
            "save.as": (["str"], "sk_doc_save({d}, {0}, {line})"),
        }
        if command not in table:
            raise SwkError(f"команда {command} пока не реализована", line)
        types, template = table[command]
        if s.span:
            first, last = (self.number(x, line) for x in s.span)
            return f"{pad}sk_doc_remove({d}, {first}, {last});\n"
        if len(s.args) != len(types):
            raise SwkError(f"{command} ожидает значений: {len(types)}", line)
        codes = [self.coerce(self.expr(a), t, line, command)
                 for a, t in zip(s.args, types)]
        at = self.number(s.at, line)
        return f"{pad}{template.format(*codes, d=d, at=at, line=line)};\n"

    def expr_method(self, e):
        if self.is_system(e.obj):
            return self.system_call(e)
        obj = self.known(self.expr(e.obj), e.line)
        args = [self.expr(a) for a in e.args]
        name, line = e.name, e.line
        if is_list(obj.type) and name == "append" and len(args) == 1:
            self.effects += 1
            item = elem(obj.type)
            ct = self.ctype(item)
            value = self.coerce(args[0], item, line, "append")
            code = self.ordered(
                [obj, args[0]], [obj.code, value], [obj.type, item],
                lambda c: f"sk_push({c[0]}, &({ct}){{{c[1]}}})")
            return Value(code, "void")
        if is_list(obj.type) and name == "pop" and not args:
            self.effects += 1
            item = elem(obj.type)
            return Value(f"(*({self.ctype(item)} *)sk_pop({obj.code}, {line}))",
                         item)
        if obj.type == "str" and name == "join" and len(args) == 1:
            parts = self.coerce(args[0], "list[str]", line, "join")
            code = self.ordered([obj, args[0]], [obj.code, parts],
                                ["str", "list[str]"],
                                lambda c: f"sk_join({c[0]}, {c[1]})")
            return Value(code, "str")
        raise SwkError(f"у типа {obj.type} нет метода {name!r} "
                       f"с таким числом аргументов", line)

    def to_str(self, v, line):
        if v.type == "str":
            return v.code
        if v.type == "bool":
            return f'({v.code} ? "true" : "false")'
        if v.type == "float":
            return f"sk_str_float({v.code})"
        if v.type in INTS:
            kind = "uint" if v.type.startswith("u") else "int"
            return f"sk_str_{kind}({v.code})"
        raise SwkError(f"значение типа {v.type} нельзя вывести целиком", line)

    # ---------- Функции ----------
    def user_call(self, f, args, line):
        """Для каждого набора типов аргументов создаётся своя версия функции."""
        if len(args) != len(f.params):
            raise SwkError(f"{f.name!r} ожидает аргументов: {len(f.params)}", line)
        self.effects += 1
        types, codes = [], []
        for value, (param, declared) in zip(args, f.params):
            if declared:
                type_ = self.check_type(declared, f.line)
            else:
                type_ = self.known(value, line).type
            types.append(type_)
            codes.append(self.coerce(value, type_, line, f"аргумент {param!r}"))
        instance = self.instance(f, tuple(types))
        if instance["returns"] is None:
            raise SwkError(f"укажите тип результата функции {f.name!r} через ->",
                           line)
        code = self.ordered(args, codes, types,
                            lambda c: f"{instance['cname']}({', '.join(c)})")
        return Value(code, instance["returns"])

    def instance(self, f, types):
        key = (f.name, types)
        if key in self.instances:
            return self.instances[key]
        number = sum(1 for name, _ in self.instances if name == f.name)
        if f.returns:
            returns = self.check_type(f.returns, f.line)
        else:
            returns = None if self.returns_value(f.body) else "void"
        info = {"cname": f"f_{f.name}" + (f"_{number}" if number else ""),
                "returns": returns, "types": types, "function": f}
        self.instances[key] = info

        outer, self.ctx = self.ctx, Context(returns)
        self.ctx.info = info
        self.ctx.env = {p: t for (p, _), t in zip(f.params, types)}
        body = self.block(f.body, 1)
        info["returns"] = self.ctx.returns or "void"
        if info["returns"] != "void" and not self.returns_always(f.body):
            raise SwkError(f"в функции {f.name!r} не во всех ветках есть return",
                           f.line)
        info["code"] = f"{self.header(info)} {{\n{self.declarations()}{body}}}\n"
        self.ctx = outer
        return info

    def header(self, info):
        params = info["function"].params
        args = ", ".join(f"{self.ctype(t)} u_{p}"
                         for (p, _), t in zip(params, info["types"]))
        result = self.ctype(info["returns"])
        return f"static {result} {info['cname']}({args or 'void'})"

    def declarations(self):
        out = ""
        for name, type_ in self.ctx.locals.items():
            if is_list(type_):
                start = f"sk_list_new(sizeof({self.ctype(elem(type_))}))"
            elif type_ == "str":
                start = '""'
            else:
                start = "0"
            out += f"    {self.ctype(type_)} u_{name} = {start};\n"
        return out

    def returns_always(self, body):
        for s in body:
            if s.kind == "Return":
                return True
            if s.kind == "Doc" and self.returns_always(s.body):
                return True
            if (s.kind == "ExprStmt" and s.expr.kind == "Method"
                    and s.expr.name == "exit" and s.expr.obj.kind == "Name"
                    and s.expr.obj.id == "sys"):
                return True
            if (s.kind == "While" and s.cond.kind == "Bool" and s.cond.value
                    and not self.has_break(s.body)):
                return True
            if (s.kind == "If" and self.returns_always(s.body)
                    and self.returns_always(s.orelse)):
                return True
        return False

    def returns_value(self, body):
        return any((s.kind == "Return" and s.value is not None)
                   or self.returns_value(getattr(s, "body", []))
                   or self.returns_value(getattr(s, "orelse", []))
                   for s in body)

    def has_break(self, body):
        return any((s.kind == "Jump" and s.action == "break")
                   or self.has_break(getattr(s, "body", []))
                   or self.has_break(getattr(s, "orelse", []))
                   for s in body)

    # ---------- Инструкции ----------
    def block(self, body, depth):
        return "".join(self.statement(s, depth) for s in body)

    def statement(self, s, depth):
        return getattr(self, "stmt_" + s.kind.lower())(s, "    " * depth, depth)

    def stmt_pass(self, s, pad, depth):
        return ""

    def stmt_exprstmt(self, s, pad, depth):
        return f"{pad}{self.expr(s.expr).code};\n"

    def declare(self, name, type_):
        self.ctx.env[name] = self.ctx.locals[name] = type_

    def stmt_assign(self, s, pad, depth):
        if s.target.kind != "Name":
            return self.assign_inside(s, pad)
        value = self.expr(s.value)
        name = s.target.id
        if name in self.ctx.env:
            type_, target = self.ctx.env[name], f"u_{name}"
        elif name in self.globals:
            type_, target = self.globals[name], f"g_{name}"
        else:
            if s.op:
                raise SwkError(f"переменная {name!r} не определена", s.line)
            if s.declared:
                type_ = self.check_type(s.declared, s.line)
            else:
                type_ = self.known(value, s.line).type
            if type_ == "void":
                raise SwkError("функция ничего не возвращает", s.line)
            self.declare(name, type_)
            target = f"u_{name}"
        if s.declared and s.declared != type_:
            raise SwkError(f"у {name!r} уже есть тип {type_}", s.line)
        if s.op:
            value = self.binary(s.op, Value(target, type_), value, s.line)
        code = self.coerce(value, type_, s.line, f"переменная {name!r}")
        return f"{pad}{target} = {code};\n"

    def assign_inside(self, s, pad):
        """Присваивание элементу списка или полю структуры."""
        value = self.expr(s.value)
        if s.target.kind == "Field":
            pointer, type_ = self.field_pointer(s.target)
        else:
            obj = self.known(self.expr(s.target.obj), s.line)
            if not is_list(obj.type):
                raise SwkError("изменять по индексу можно только список, "
                               "строки неизменяемы", s.line)
            index = self.integer(s.target.index, s.line)
            pointer, type_ = self.index_pointer(s.target, obj, index)
        inner, v, p = pad + "    ", self.temp("v"), self.temp("p")
        ct = self.ctype(type_)
        # Сначала значение, потом адрес: append внутри значения двигает память
        if not s.op:
            code = self.coerce(value, type_, s.line, "присваивание")
            first, result = f"{ct} {v} = {code};", v
        else:
            first = ""
            if value.const is None:
                first = f"{self.ctype(value.type)} {v} = {value.code};"
                value = Value(v, value.type)
            current = Value(f"(*{p})", type_)
            result = self.coerce(self.binary(s.op, current, value, s.line),
                                 type_, s.line, "присваивание")
        return (f"{pad}{{\n{inner}{first}\n{inner}{ct} *{p} = {pointer};\n"
                f"{inner}*{p} = {result};\n{pad}}}\n")

    def stmt_global(self, s, pad, depth):
        if not self.ctx.is_main:
            raise SwkError("var.global пишется вне функций", s.line)
        if s.name in self.globals or s.name in self.ctx.env:
            raise SwkError(f"переменная {s.name!r} уже есть", s.line)
        value = self.expr(s.value)
        type_ = (self.check_type(s.declared, s.line) if s.declared
                 else self.known(value, s.line).type)
        code = self.coerce(value, type_, s.line, f"переменная {s.name!r}")
        self.globals[s.name] = type_
        return f"{pad}g_{s.name} = {code};\n"

    def stmt_return(self, s, pad, depth):
        if self.ctx.is_main:
            raise SwkError("return можно использовать только в функции", s.line)
        if s.value is None:
            if self.ctx.returns not in (None, "void"):
                raise SwkError("return без значения", s.line)
            self.ctx.returns = "void"
            return f"{pad}return;\n"
        value = self.expr(s.value)
        if self.ctx.returns is None:
            # Тип из первого return нужен рекурсивным вызовам
            self.ctx.returns = self.ctx.info["returns"] = \
                self.known(value, s.line).type
        code = self.coerce(value, self.ctx.returns, s.line, "return")
        return f"{pad}return {code};\n"

    def stmt_if(self, s, pad, depth):
        cond = self.coerce(self.expr(s.cond), "bool", s.line, "условие if")
        out = f"{pad}if ({cond}) {{\n{self.block(s.body, depth + 1)}{pad}}}\n"
        if s.orelse:
            out += f"{pad}else {{\n{self.block(s.orelse, depth + 1)}{pad}}}\n"
        return out

    def loop_body(self, s, depth):
        self.counter += 1
        number = self.counter
        self.ctx.loops.append((s.name, number))
        body = self.block(s.body, depth + 1)
        self.ctx.loops.pop()
        return body + "    " * (depth + 1) + f"cont_{number}: ;\n", number

    def stmt_while(self, s, pad, depth):
        cond = self.coerce(self.expr(s.cond), "bool", s.line, "условие while")
        body, number = self.loop_body(s, depth)
        return f"{pad}while ({cond}) {{\n{body}{pad}}}\n{pad}brk_{number}: ;\n"

    def loop_variable(self, name, type_, line):
        if name not in self.ctx.env:
            self.declare(name, type_)
        elif self.ctx.env[name] != type_:
            raise SwkError(f"переменная цикла {name!r} должна быть {type_}", line)

    def stmt_range(self, s, pad, depth):
        args = [self.expr(a) for a in s.args]
        if len(args) == 1:
            args.insert(0, constant(0))
        if len(args) == 2:
            args.append(constant(1))
        if args[2].const == 0:
            raise SwkError("шаг range не может быть 0", s.line)
        for a in args:
            if a.type not in INTS:
                raise SwkError("range принимает только целые числа", s.line)
        self.loop_variable(s.var, "int", s.line)
        body, n = self.loop_body(s, depth)
        inner = pad + "    "
        start, stop, step = (a.code for a in args)
        return (f"{pad}{{\n"
                f"{inner}int64_t start_{n} = {start};\n"
                f"{inner}int64_t stop_{n} = {stop};\n"
                f"{inner}int64_t step_{n} = {step};\n"
                f"{inner}for (int64_t i_{n} = start_{n}; step_{n} > 0 ? "
                f"i_{n} < stop_{n} : i_{n} > stop_{n}; i_{n} += step_{n}) {{\n"
                f"{inner}u_{s.var} = i_{n};\n{body}"
                f"{inner}}}\n{pad}}}\n{pad}brk_{n}: ;\n")

    def stmt_for(self, s, pad, depth):
        seq = self.known(self.expr(s.iterable), s.line)
        if seq.type != "str" and not is_list(seq.type):
            raise SwkError("for обходит range, список или строку", s.line)
        item = "str" if seq.type == "str" else elem(seq.type)
        self.loop_variable(s.var, item, s.line)
        body, n = self.loop_body(s, depth)
        inner = pad + "    "
        if seq.type == "str":
            length, current = f"sk_len(seq_{n})", f"sk_char_at(seq_{n}, i_{n}, {s.line})"
        else:
            length = f"seq_{n}->len"
            current = f"(({self.ctype(item)} *)seq_{n}->data)[i_{n}]"
        return (f"{pad}{{\n{inner}{self.ctype(seq.type)} seq_{n} = {seq.code};\n"
                f"{inner}for (int64_t i_{n} = 0; i_{n} < {length}; i_{n}++) {{\n"
                f"{inner}u_{s.var} = {current};\n{body}"
                f"{inner}}}\n{pad}}}\n{pad}brk_{n}: ;\n")

    def stmt_jump(self, s, pad, depth):
        for name, number in reversed(self.ctx.loops):
            if s.label is None or s.label == name:
                prefix = "brk" if s.action == "break" else "cont"
                return f"{pad}goto {prefix}_{number};\n"
        where = f"цикл {s.label!r}" if s.label else "цикл"
        raise SwkError(f"loop.{s.action}: {where} не найден", s.line)

    # ---------- Вся программа ----------
    def struct_code(self):
        declarations, bodies = "", ""
        for name, s in self.structs.items():
            for _, type_ in s.fields:
                self.check_type(type_, s.line)
            declarations += f"struct s_{name};\n"
            members = "".join(f"    {self.ctype(t)} m_{f};\n" for f, t in s.fields)
            args = ", ".join(f"{self.ctype(t)} m_{f}" for f, t in s.fields)
            copies = "".join(f"    p->m_{f} = m_{f};\n" for f, _ in s.fields)
            bodies += (f"struct s_{name} {{\n{members}}};\n"
                       f"static struct s_{name} *n_{name}({args}) {{\n"
                       f"    struct s_{name} *p = (struct s_{name} *)"
                       f"sk_new(sizeof *p);\n{copies}    return p;\n}}\n")
        return declarations + bodies

    def compile(self):
        structs = self.struct_code()
        # Сначала глобальные переменные: функции должны знать их типы
        self.ctx = Context(is_main=True)
        main = self.block(self.main, 1)
        main_locals = self.declarations()
        # Функции без вызовов тоже проверяем, если известны типы параметров
        used = {name for name, _ in self.instances}
        for f in self.functions.values():
            if f.name not in used and all(t for _, t in f.params):
                self.instance(f, tuple(self.check_type(t, f.line)
                                       for _, t in f.params))
        out = RUNTIME + structs
        out += "".join(f"static {self.ctype(t)} g_{n};\n"
                       for n, t in self.globals.items())
        out += "".join(self.header(i) + ";\n" for i in self.instances.values())
        out += "\n" + "\n".join(i["code"] for i in self.instances.values())
        return (out + "\nint main(int argc, char **argv) {\n    sk_argc = argc;\n    sk_argv = argv;\n    sk_setup();\n"
                + main_locals + main + "    return 0;\n}\n")


# ====================================================================
# 4. Маленькая библиотека времени выполнения на C
# ====================================================================
# Общая с компилятором на SweetKey (swkc.swk)
RUNTIME = (Path(__file__).resolve().parent / "runtime.c").read_text(encoding="utf-8")


# ====================================================================
# 5. Запуск
# ====================================================================
def translate(source, folder=Path("."), kernel=False):
    """Разбирает программу вместе с подключёнными файлами и переводит в C."""
    functions, structs, globals_, seen = {}, {}, [], set()

    def add(text, label):
        parser = Parser(tokenize(text))
        new_functions, new_structs, main = parser.parse()
        wanted = re.findall(r"(?m)^/#([^\s#]+\.swk)\s*$", text) + parser.uses
        for name in wanted:
            if name in seen:
                continue
            seen.add(name)
            try:
                add((folder / name).read_text(encoding="utf-8-sig"), name)
            except OSError:
                raise SwkError(f"не найден подключаемый файл {name}")
            except SwkError as error:
                raise SwkError(f"в файле {name}: {error}")
        for table, new in ((functions, new_functions), (structs, new_structs)):
            for name, node in new.items():
                if name in functions or name in structs:
                    raise SwkError(f"имя {name!r} объявлено дважды")
                table[name] = node
        if label is None:
            return main
        # Из подключённого файла берём только объявления и var.global
        globals_.extend(s for s in main if s.kind == "Global")
        return []

    main = add(source, None)
    code = Compiler(functions, structs, globals_ + main).compile()
    return kernel_code(code) if kernel else code


def kernel_code(code):
    """Меняет обычную библиотеку на библиотеку ядра."""
    program = code[len(RUNTIME):]
    missing = re.search(r"\b(sk_read|sk_write|sk_exists|sk_create|sk_doc\w*|sk_run|"
                        r"sk_args|sk_file_size|sk_to_float|sk_str_float|sin|cos|"
                        r"sqrt|fabs|pow|llround)\(", program)
    if missing:
        raise SwkError("в ядре пока нет файлов, запуска программ и дробных "
                       f"чисел (использовано: {missing.group(1)})")
    here = Path(__file__).resolve().parent
    shared = RUNTIME[RUNTIME.index("/* ---------- Списки"):
                     RUNTIME.index("/* ---------- Файлы и система")]
    library = (here / "kernel.c").read_text(encoding="utf-8")
    return library.replace("/*@SHARED@*/", shared) + program


def build_kernel(code, folder):
    """Собирает ядро: 32-битный ELF, который QEMU загружает сам."""
    c_file, elf = Path(folder) / "kernel.c", Path(folder) / "kernel.elf"
    c_file.write_text(code, encoding="utf-8")
    script = Path(__file__).resolve().parent / "kernel.ld"
    compiler = find_c_compiler()
    if "ziglang" in compiler:
        target = ["-target", "x86-freestanding-none", "-fno-sanitize=all"]
    else:
        target = ["-m32", "-static", "-Wl,--build-id=none",
                  "-Wl,-z,max-page-size=0x1000"]
    command = compiler + target + [
        "-O2", "-fwrapv", "-w", "-ffreestanding", "-fno-builtin", "-nostdlib",
        "-fno-pic", "-fno-stack-protector", "-mno-sse", "-mno-mmx",
        "-T", str(script), str(c_file), "-o", str(elf)]
    if subprocess.run(command).returncode != 0:
        sys.exit("///error/// компилятор C не смог собрать ядро")
    return elf


def find_qemu():
    found = shutil.which("qemu-system-i386")
    default = Path(r"C:\Program Files\qemu\qemu-system-i386.exe")
    return found or (str(default) if default.exists() else None)


def run_kernel(code, path):
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        target = path.with_suffix(".elf")
        shutil.copy2(build_kernel(code, folder), target)
    print(f"Ядро собрано: {target.name}")
    qemu = find_qemu()
    if not qemu:
        sys.exit("QEMU не найден. Установите его и повторите команду.")
    print("Запускаю QEMU. Чтобы выйти, закройте его окно.")
    sys.exit(subprocess.run([qemu, "-kernel", str(target)]).returncode)


def find_c_compiler():
    if importlib.util.find_spec("ziglang"):
        return [sys.executable, "-m", "ziglang", "cc"]
    for name in ("gcc", "clang"):
        if shutil.which(name):
            return [name]
    sys.exit("Не найден компилятор C. Установите его: pip install ziglang")


def build(code, folder):
    """Собирает код на C в папке folder и возвращает путь к программе."""
    c_file = Path(folder) / "program.c"
    exe = Path(folder) / ("program.exe" if os.name == "nt" else "program.out")
    c_file.write_text(code, encoding="utf-8")
    command = find_c_compiler() + [str(c_file), "-O2", "-fwrapv", "-w",
                                   "-o", str(exe)]
    command.append("-lshell32" if os.name == "nt" else "-lm")
    if subprocess.run(command).returncode != 0:
        sys.exit("///error/// компилятор C завершился с ошибкой")
    return exe


def main():
    args = sys.argv[1:]
    if not args:
        sys.exit("Использование: python sweetkey.py программа.swk "
                 "[аргументы программы | --exe | --kernel]")
    program_args = args[1:]
    kernel = program_args == ["--kernel"]
    keep = program_args == ["--exe"]
    path = Path(args[0]).resolve()
    try:
        code = translate(path.read_text(encoding="utf-8-sig"), path.parent,
                         kernel)
    except (SwkError, OSError, UnicodeError) as error:
        sys.exit(f"///error/// {error}")

    if kernel:
        run_kernel(code, path)

    suffix = ".exe" if os.name == "nt" else ".out"
    # Всё промежуточное (.c, .pdb, .exe) живёт во временной папке
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        exe = build(code, folder)
        if keep:
            target = path.with_suffix(suffix)
            shutil.copy2(exe, target)
            print(f"Сохранено: {target.name}")
            status = 0
        else:
            try:
                status = subprocess.run([str(exe), *program_args]).returncode
            except KeyboardInterrupt:
                status = 0
    sys.exit(status)


if __name__ == "__main__":
    main()
