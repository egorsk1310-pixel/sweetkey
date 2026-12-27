# SweetKey OS v0.5

Операционная система, написанная на языке **SweetKey** — компилируется в C и запускается в QEMU.

```
========================================
  SweetKey OS Shell v0.5
  Type help for commands
========================================
```

---

## Что это

SweetKey OS — минимальная ОС с текстовой оболочкой, работающая в реальном режиме x86 (Multiboot).
Написана на SweetKey, транслируется в C компилятором `sweetkey.py`, собирается в 32-битный ELF и запускается в QEMU.

**Возможности:**

- Текстовый режим VGA 80×25 (адрес `0xB8000`) с 16 цветами
- Клавиатура PS/2 (опрос портов `0x60`/`0x64`)
- Куча 8 МБ с `alloc`/`free`/`alloc_page`
- Порты ввода-вывода (`in`/`out`)
- Математика (`abs`, `sqrt`, `pow`, `max`, `min`, `random`)
- Структуры, циклы, функции, списки, строки
- Оболочка с командами

---

## Быстрый старт

### Требования

- Python 3.10+
- Компилятор C: `gcc` / `clang` или `pip install ziglang`
- QEMU: `qemu-system-i386` (Windows: `C:\Program Files\qemu\qemu-system-i386.exe`)

### Сборка и запуск

```bash
python sweetkey.py shell_svg.swk --kernel
```

Компилятор:

1. Разбирает `shell_svg.swk`
2. Генерирует C-код
3. Склеивает с `kernel.c` (заменяя `/*@SHARED@*/`)
4. Собирает 32-битный ELF через `gcc -m32 -ffreestanding -nostdlib`
5. Запускает QEMU с `-kernel kernel.elf`

### Важно: путь без кириллицы

QEMU на Windows не открывает файлы с русскими буквами в пути.
Переименуйте папку `ОС V1` → `OS_V1` или используйте относительный путь `kernel.elf`.

---

## Команды оболочки

| Команда | Описание |
| --- | --- |
| `help` | Список команд |
| `hello` | Приветствие |
| `version` | Версия ОС |
| `clear` | Очистить экран |
| `banner TEXT` | Вывести баннер |
| `echo TEXT` | Вывести текст |
| `color N` | Цвет текста (0–15) |
| `bg N` | Цвет фона (0–15) |
| `cursor X Y` | Позиция курсора |
| `scroll` | Прокрутить экран |
| `vga` | Демо VGA |
| `keyboard` | Демо клавиатуры |
| `memory` | Демо памяти |
| `math` | Демо математики |
| `loops` | Демо циклов |
| `ports` | Демо портов |
| `structs` | Демо структур |
| `inputs` | Демо ввода |
| `builtins` | Демо встроенных функций |
| `calc` | Калькулятор |
| `exit` / `q` | Выход |

---

## Цвета VGA

| Код | Цвет | Код | Цвет |
| --- | --- | --- | --- |
| 0 | Чёрный | 8 | Тёмно-серый |
| 1 | Синий | 9 | Ярко-синий |
| 2 | Зелёный | 10 | Ярко-зелёный |
| 3 | Циан | 11 | Ярко-циан |
| 4 | Красный | 12 | Ярко-красный |
| 5 | Малиновый | 13 | Ярко-малиновый |
| 6 | Коричневый | 14 | Жёлтый |
| 7 | Серый | 15 | Белый |

Пример:

```text
> color 14
[ OK ] цвет текста = 14
> bg 1
[ OK ] цвет фона = 1
```

---

## Демо-режимы

### vga — видеорежим

Показывает:

- Таблицу цветов
- Смену цветов текста/фона
- Позиционирование курсора
- Прокрутку экрана
- Проверку `keyboard.pressed('Esc')` / `('Enter')`

### keyboard — клавиатура

Демонстрирует:

- `keyboard.init()`
- `keyboard.flush()`
- `keyboard.set_layout('ru')`
- `keyboard.wait()` — ожидание клавиши
- `keyboard.read()` — чтение без ожидания
- `keyboard.buffer()` — содержимое буфера
- `keyboard.pressed('Esc')` / `('Enter')`

### memory — память

Показывает:

- `memory.available()` — свободно байт
- `memory.used()` — занято байт
- `memory.alloc(64)` — выделить 64 байта
- `memory.alloc(128)` — выделить 128 байт
- `memory.alloc_page()` — выделить страницу (4096 байт)
- `memory.free(ptr)` — освободить
- `memory.free_page(ptr)` — освободить страницу

### math — математика

```text
> math
abs(-42) = 42
abs(42) = 42
max(3, 7, 5, 1, 9) = 9
min(3, 7, 5, 1, 9) = 1
random(1, 100) = 57
random(1, 6) = 4
```

### loops — циклы

Демонстрирует:

- Вложенные именованные циклы (`name='outer'`, `name='inner'`)
- `loop.break('inner')` — выход из внутреннего
- `loop.continue('outer')` — переход к следующей итерации внешнего
- `loop.break('outer')` — выход из внешнего
- Цикл с шагом `range(10, 0, -2)`
- Обход строки `for ch in 'SweetKey'`

### ports — порты

```text
> ports
COM1 = 0x3F8
ABC
outb(0x3F8, "A", "B", "C")
inb(0x3F8) = 10
outw/inw = 4660
outl/inl = 305419896
```

Порт `0x3F8` (COM1) выводит символы на экран — удобно для отладки.

### structs — структуры

```text
> structs
p1 = Point(10, 20)
p2 = Point(3, 4)
c.fg = 14
c.bg = 1
Цвет из структуры!
```

### inputs — ввод

```text
> inputs
Введите строку: Привет
input() -> Привет
Введите число: 42
input.int() -> 42
n * 2 = 84
Введите символ: A
input.char() -> A
```

### builtins — встроенные функции

```text
> builtins
str(42) = 42
str(true) = true
int("123") = 123
len("SweetKey") = 8
len("Привет") = 6
len([1,2,3]) = 3
ord("A") = 65
chr(65) = A
chr(0x44F) = я
s = SweetKey OS
s[0:5] = Sweet
s[6:] = Key OS
s[0] = S
lst = [10, 20, 30]
lst[1] = 20
после append(40): len = 4
pop() = 40
len после pop = 3
true and false = false
true or false = true
not true = false
```

### calc — калькулятор

```text
> calc
Первое число: 10
Операция (+, -, *, /, %): *
Второе число: 5
10 * 5 = 50
```

Целочисленный: `+`, `-`, `*`, `/`, `%`. Деление на ноль — ошибка.

---

## Технические детали

### VGA

- Текстовый режим 80×25
- Видеопамять: `0xB8000`
- Каждый символ: 2 байта (символ + атрибут)
- Атрибут: `(bg << 4) | fg`
- Курсор: порты `0x3D4`/`0x3D5` (CRTC)
- Прокрутка: сдвиг строк вверх + очистка последней

### Клавиатура

- PS/2, опрос порта `0x64` (статус) и `0x60` (данные)
- Скан-коды: `0x2A`/`0x36` — Shift, `0xE0` — extended
- Раскладка: US (английская), русская не поддерживается
- Буфер: 64 символа

### Память

- Куча: 8 МБ (`sk_heap`)
- Аллокатор: first-fit + free-list
- Заголовок блока: 16 байт (size + next)
- `memory.alloc(size)` — выделить
- `memory.alloc_page()` — 4096 байт
- `memory.free(ptr)` — освободить
- `memory.used()` / `memory.available()` — статистика

### Порты

- `ports.outb(port, val)` — записать байт
- `ports.inb(port)` — прочитать байт
- `ports.outw(port, val)` / `ports.inw(port)` — слово (16 бит)
- `ports.outl(port, val)` / `ports.inl(port)` — двойное слово (32 бита)
- Специальный порт `0x3F8` (COM1) — выводит символ на экран

### Математика

- `math.abs(x)` — модуль
- `math.sqrt(x)` — целочисленный корень
- `math.pow(x, y)` — целочисленная степень
- `math.max(a, b, ...)` / `math.min(a, b, ...)` — экстремумы
- `math.random(a, b)` — случайное число [a, b]

---

## Ограничения ядра

| Функция | Статус |
| --- | --- |
| `text.*` (файлы) | ❌ panic — нет ФС |
| `sys.run` | ❌ -1 — нет процессов |
| `sys.args` | ⚠️ пустой список |
| `float`, `str(float)` | ❌ — нет `sk_to_float`/`sk_str_float` |
| `sin`, `cos`, `round` | ❌ — нет в `kernel.c` |
| Русские буквы в VGA | ❌ — шрифт VGA только ASCII (русские → `?`) |

---

## Архитектура

```text
shell_svg.swk          — исходник ОС (SweetKey)
        │
        │  sweetkey.py
        ▼
   C-код (программа)
        │
        │  + kernel.c (библиотека ядра)
        │  + @SHARED@ (списки, строки)
        │  + kernel.ld (линкер-скрипт)
        ▼
   kernel.elf          — 32-битный ELF
        │
        │  qemu-system-i386
        ▼
   SweetKey OS в QEMU
```

---

## Файлы

| Файл | Назначение |
| --- | --- |
| `sweetkey.py` | Компилятор SweetKey → C → ELF |
| `runtime.c` | Библиотека для пользовательских программ (libc + эмуляция) |
| `kernel.c` | Библиотека для ядра (без libc, VGA, PS/2, куча) |
| `kernel.ld` | Линкер-скрипт (Multiboot, загрузка с 1 МБ) |
| `shell_svg.swk` | Исходник SweetKey OS |
| `kernel.elf` | Собранное ядро (создаётся при сборке) |

---

## Multiboot

Ядро загружается через Multiboot 1 — QEMU передаёт управление на `_start`:

```asm
_start:
  cli
  mov $stack_top, %esp
  cld
  call sk_kernel_start
1: hlt
  jmp 1b
```

- `cli` — запретить прерывания
- стек 64 КБ (`stack_top`)
- `cld` — сбросить флаг направления
- `sk_kernel_start` → `main(0, NULL)`

Заголовок Multiboot:

```asm
.long 0x1BADB002    # magic
.long 0             # flags
.long -0x1BADB002   # checksum
```

---

## Известные ограничения

- Нет прерываний — клавиатура опрашивается в цикле, `hlt` заменён на pause
- Нет MMU — используется физическая адресация, `memory.map`/`unmap` — no-op
- Нет файловой системы — `text.*` вызывают panic
- Нет процессов — `sys.run` возвращает -1
- Русские буквы в VGA — заменяются на `?` (шрифт VGA 8×16 только ASCII)
- 32-битный режим — не поддерживает 64-битные адреса

---

## Расширение

### Добавить команду

В `shell_svg.swk`:

```swk
def cmd_mycmd():
    vga.print('Моя команда!\n')

def main():
    ...
    elif command == 'mycmd':
        cmd_mycmd()
```

### Добавить системную функцию

В `kernel.c`:

```c
static void sk_myfunc(void) {
    sk_vga_print("myfunc\n");
}
```

В `sweetkey.py` в `TABLE`:

```python
"vga.myfunc": ([], "void", "sk_myfunc()"),
```

### Добавить цвет VGA

```swk
vga.set_color(fg=0x0F, bg=0x01)  # белый на синем
vga.print('Текст\n')
```
