[<- Условия и циклы](./03_conditions_and_loops.md) | [Оглавление](./00_index.md) | [Разработка ОС: Загрузчик ->](../osdev_guide/high_level/01_bootloader.md)

---

# Функции, коллекции, классы и модули

## Функции (`def`)

Функция объединяет кусок кода под общим именем, чтобы его можно было вызывать много раз:

```python
def greet(name):
    print("Привет,", name)

greet("Анна")
greet("Иван")
```

### Значения по умолчанию и `return`

Параметрам можно задавать значения по умолчанию, а результат возвращать через `return`:

```python
def add(a, b=1):
    return a + b

print(add(5, 3))  # 8
print(add(5))     # 6
```

### Глобальные переменные (`global`)

Если внутри функции нужно изменить переменную, объявленную снаружи, укажите её через `global`:

```python
counter = 0

def inc():
    global counter
    counter = counter + 1

inc()
inc()
print(counter)  # 2
```

## Списки

```python
nums = [10, 20, 30]
print(nums[0])   # 10

nums[1] = 25
for n in nums:
    print(n)
```

## Классы и перечисления (`Enum`)

Простой класс с полями и методом:

```python
class Point:
    def __init__(self, x, y):
        self.x = x
        self.y = y

    def show(self):
        print(self.x, self.y)

p = Point(3, 4)
p.show()
```

Перечисление удобно для набора именованных состояний:

```python
class Mode(Enum):
    IDLE = 0
    RUNNING = 1
    DONE = 2

state = Mode.RUNNING
if state == Mode.RUNNING:
    print("Работает")
```

## Обработка ошибок (`try` / `except`)

```python
try:
    x = 10 // 0
except ZeroDivisionError:
    print("На ноль делить нельзя")
```

## Модули (`import`)

Подключать встроенные модули и свои соседние `.tns`-файлы можно через `import`:

```python
import math
import random

s = math.sin(90)           # 100 (масштаб x100)
d = random.randint(1, 6)
print(s, d)
```

На этом базовый обзор языка закончен. Дальше можно перейти к разработке собственной операционной системы — в [Главе 1](../osdev_guide/high_level/01_bootloader.md).

---

[<- Условия и циклы](./03_conditions_and_loops.md) | [Оглавление](./00_index.md) | [Разработка ОС: Загрузчик ->](../osdev_guide/high_level/01_bootloader.md)
