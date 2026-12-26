import os
import tempfile
import unittest
from tensorlang.driver.compiler import TensorLangCompiler
from tensorlang.frontend.parser import Parser
from tensorlang.codegen import CodeGenerator


def generate_asm(code: str, opt_level: int = 1) -> str:
    parser = Parser()
    ast = parser.parse(code.splitlines())
    codegen = CodeGenerator(opt_level=opt_level)
    asm_lines = codegen.generate(ast)
    meta_strings = "; STRINGS: " + " | ".join(codegen.strings)
    meta_vars = "; VARS: " + " | ".join(codegen.variables.keys())
    return "\n".join(asm_lines + [meta_strings, meta_vars])


class TestMetanitChapter3(unittest.TestCase):
    """Comprehensive tests for all Metanit Python Chapter 3 OOP articles (7.1 - 7.8)."""

    def test_7_1_classes_and_objects(self):
        # 1. Single-line class Person: pass
        code1 = '''class Person: pass
tom = Person()
'''
        asm1 = generate_asm(code1)
        self.assertIn("tom", asm1)

        # 2. __init__, attributes, dynamic attributes, modifying attributes
        code2 = '''class Person:
    def __init__(self, name, age):
        self.name = name
        self.age = age

tom = Person("Tom", 22)
print(tom.name)
print(tom.age)
tom.age = 37
print(tom.age)
tom.company = "Microsoft"
print(tom.company)
'''
        asm2 = generate_asm(code2)
        self.assertIn("Tom", asm2)
        self.assertIn("Microsoft", asm2)
        self.assertIn("37", asm2)

        # 3. Missing attribute raises AttributeError
        code_err = '''class Person:
    def __init__(self, name, age):
        self.name = name
        self.age = age

tom = Person("Tom", 22)
print(tom.company)
'''
        with self.assertRaises(AttributeError) as ctx:
            generate_asm(code_err)
        self.assertIn("company", str(ctx.exception))

        # 4. Methods and self calls
        code3 = '''class Person:
    def __init__(self, name, age):
        self.name = name
        self.age = age

    def display_info(self):
        print(f"Name: {self.name}  Age: {self.age}")

    def say(self, message):
        print(message)

    def say_hello(self):
        self.say("Hello work")

tom = Person("Tom", 22)
tom.display_info()
tom.say_hello()
bob = Person("Bob", 43)
bob.display_info()
'''
        asm3 = generate_asm(code3)
        self.assertIn("Tom", asm3)
        self.assertIn("Bob", asm3)
        self.assertIn("Hello work", asm3)

        # 5. Destructor __del__ in function scope and global scope
        code4 = '''class Person:
    def __init__(self, name):
        self.name = name
        print("Создан человек с именем", self.name)

    def __del__(self):
        print("Удален человек с именем", self.name)

def create_person():
    tom = Person("Tom")

create_person()
print("Конец программы")
'''
        asm4 = generate_asm(code4)
        self.assertIn("Person___del__", asm4)
        self.assertIn("Удален человек с именем", asm4)

    def test_7_2_encapsulation_and_properties(self):
        # 1. Private attributes name mangling (__name -> _Person__name)
        code1 = '''class Person:
    def __init__(self, name, age):
        self.__name = name
        self.__age = age

    def print_person(self):
        print(f"Имя: {self.__name}\\tВозраст: {self.__age}")

tom = Person("Tom", 39)
tom.__name = "Человек-паук"
tom.print_person()
tom._Person__name = "Человек-паук"
tom.print_person()
'''
        asm1 = generate_asm(code1)
        self.assertIn("_Person__name", asm1)

        # Reading unassigned private attribute from outside raises AttributeError
        code_err1 = '''class Person:
    def __init__(self, name, age):
        self.__name = name
        self.__age = age

tom = Person("Tom", 39)
print(tom.__age)
'''
        with self.assertRaises(AttributeError) as ctx1:
            generate_asm(code_err1)
        self.assertIn("__age", str(ctx1.exception))

        # 2. Getters/setters and chained comparison 0 < age < 110 + @property and @age.setter
        code2 = '''class Person:
    def __init__(self, name, age):
        self.__name = name
        self.__age = age

    @property
    def age(self):
        return self.__age

    @age.setter
    def age(self, age):
        if 0 < age < 110:
            self.__age = age
        else:
            print("Недопустимый возраст")

    @property
    def name(self):
        return self.__name

    def print_person(self):
        print(f"Имя: {self.__name}\\tВозраст: {self.__age}")

tom = Person("Tom", 39)
tom.print_person()
tom.age = -3486
print(tom.age)
tom.age = 25
tom.print_person()
'''
        asm2 = generate_asm(code2)
        self.assertIn("Person__prop_get_age", asm2)
        self.assertIn("Person__prop_set_age", asm2)
        self.assertIn("Недопустимый возраст", asm2)

        # Assigning to read-only @property raises AttributeError
        code_err2 = '''class Person:
    def __init__(self, name):
        self.__name = name

    @property
    def name(self):
        return self.__name

tom = Person("Tom")
tom.name = "Bob"
'''
        with self.assertRaises(AttributeError) as ctx2:
            generate_asm(code_err2)
        self.assertIn("name", str(ctx2.exception))

    def test_7_3_inheritance_and_multiple_inheritance(self):
        # Single inheritance
        code1 = '''class Person:
    def __init__(self, name):
        self.__name = name

    @property
    def name(self):
        return self.__name

    def display_info(self):
        print(f"Name: {self.__name}")

class Employee(Person):
    def work(self):
        print(f"{self.name} works")

tom = Employee("Tom")
print(tom.name)
tom.display_info()
tom.work()
'''
        asm1 = generate_asm(code1)
        self.assertIn("Employee_work", asm1)
        self.assertIn("Employee_display_info", asm1)

        # Accessing parent private attribute __name directly in subclass raises AttributeError
        code_err = '''class Person:
    def __init__(self, name):
        self.__name = name

class Employee(Person):
    def work(self):
        print(f"{self.__name} works")

tom = Employee("Tom")
tom.work()
'''
        with self.assertRaises(AttributeError) as ctx:
            generate_asm(code_err)
        self.assertIn("_Employee__name", str(ctx.exception))

        # Multiple inheritance WorkingStudent(Employee, Student)
        code2 = '''class Employee:
    def __init__(self, name):
        self.__name = name

    @property
    def name(self):
        return self.__name

    def work(self):
        print(f"{self.name} works")

class Student:
    def __init__(self, name):
        self.__name = name

    @property
    def name(self):
        return self.__name

    def study(self):
        print(f"{self.name} studies")

class WorkingStudent(Employee, Student):
    pass

tom = WorkingStudent("Tom")
tom.work()
tom.study()
'''
        asm2 = generate_asm(code2)
        self.assertIn("WorkingStudent_work", asm2)
        self.assertIn("WorkingStudent_study", asm2)

    def test_7_4_overriding_super_and_isinstance(self):
        code = '''class Person:
    def __init__(self, name):
        self.__name = name

    @property
    def name(self):
        return self.__name

    def do_nothing(self):
        print(f"{self.name} does nothing")

class Employee(Person):
    def work(self):
        print(f"{self.name} works")

class Student(Person):
    def study(self):
        print(f"{self.name} studies")

def act(person):
    if isinstance(person, Student):
        person.study()
    elif isinstance(person, Employee):
        person.work()
    elif isinstance(person, Person):
        person.do_nothing()

tom = Employee("Tom")
bob = Student("Bob")
sam = Person("Sam")

act(tom)
act(bob)
act(sam)
'''
        asm = generate_asm(code)
        self.assertIn("Employee_work", asm)
        self.assertIn("Student_study", asm)
        self.assertIn("Person_do_nothing", asm)

        # super().__init__ and super().display_info()
        code_super = '''class Person:
    def __init__(self, name):
        self.__name = name

    @property
    def name(self):
        return self.__name

    def display_info(self):
        print(f"Name: {self.__name}")

class Employee(Person):
    def __init__(self, name, company):
        super().__init__(name)
        self.company = company

    def display_info(self):
        super().display_info()
        print(f"Company: {self.company}")

    def work(self):
        print(f"{self.name} works")

tom = Employee("Tom", "Microsoft")
tom.display_info()
'''
        asm_super = generate_asm(code_super)
        self.assertIn("Person___init__", asm_super)
        self.assertIn("Person_display_info", asm_super)
        self.assertIn("Microsoft", asm_super)

    def test_7_5_class_attributes_and_staticmethod(self):
        code1 = '''class Person:
    type = "Person"
    default_name = "Undefined"

    def __init__(self, name):
        if name:
            self.name = name
        else:
            self.name = Person.default_name

tom = Person("Tom")
bob = Person("")
print(tom.name)
print(bob.name)
print(Person.type)
print(tom.type)
Person.type = "Class Person"
print(Person.type)
print(bob.type)
'''
        asm1 = generate_asm(code1)
        self.assertIn("__clsattr_Person_type", asm1)
        self.assertIn("__clsattr_Person_default_name", asm1)
        self.assertIn("Undefined", asm1)

        # Instance attribute shadowing class attribute & @staticmethod
        code2 = '''class Person:
    __type = "Person"

    @staticmethod
    def print_type():
        print(Person.__type)

Person.print_type()
tom = Person()
tom.print_type()
'''
        asm2 = generate_asm(code2)
        self.assertIn("Person_print_type", asm2)
        self.assertIn("__clsattr_Person__Person__type", asm2)

    def test_7_6_object_and_str(self):
        code1 = '''class Person:
    def __init__(self, name, age):
        self.name = name
        self.age = age

    def display_info(self):
        print(self)

    def __str__(self):
        return f"Name: {self.name}  Age: {self.age}"

tom = Person("Tom", 23)
print(tom)
tom.display_info()
'''
        asm1 = generate_asm(code1)
        self.assertIn("call user_func_Person___str__", asm1)

        # Default __str__ when not defined
        code2 = '''class Person:
    def __init__(self, name, age):
        self.name = name
        self.age = age

tom = Person("Tom", 23)
print(tom)
'''
        asm2 = generate_asm(code2)
        self.assertIn("<__main__.Person object at ", asm2)
        self.assertIn(".hex_addr_loop_", asm2)
        self.assertIn("call user_func_Person___str__", asm2)

    def test_7_7_operator_overloading(self):
        # 1. __add__ returning new Counter and primitive int
        code1 = '''class Counter:
    def __init__(self, value):
        self.value = value

    def __add__(self, other):
        return Counter(self.value + other.value)

counter1 = Counter(5)
counter2 = Counter(15)
counter3 = counter1 + counter2
print(counter3.value)
'''
        asm1 = generate_asm(code1)
        self.assertIn("Counter___add__", asm1)

        # 2. __bool__ in if and while
        code2 = '''class Counter:
    def __init__(self, value):
        self.value = value

    def __bool__(self):
        return self.value > 0

counter1 = Counter(3)
while(counter1):
    print("Counter1: ", counter1.value)
    counter1.value -= 1
'''
        asm2 = generate_asm(code2)
        self.assertIn("Counter___bool__", asm2)

        # 3. Comparison operators (__gt__, __lt__, __eq__, __ne__, __le__, __ge__)
        code3 = '''class Counter:
    def __init__(self, value):
        self.value = value

    def __gt__(self, other):
        return self.value > other.value

    def __lt__(self, other):
        return self.value < other.value

    def __eq__(self, other):
        return self.value == other.value

    def __ne__(self, other):
        return not (self == other)

    def __le__(self, other):
        return not (self > other)

    def __ge__(self, other):
        return not (self < other)

c1 = Counter(1)
c2 = Counter(2)
if c1 > c2:
    print("c1 > c2")
elif c1 < c2:
    print("c1 < c2")
print(c1 == c2)
print(c1 != c2)
print(c1 <= c2)
print(c1 >= c2)
'''
        asm3 = generate_asm(code3)
        self.assertIn("Counter___gt__", asm3)
        self.assertIn("Counter___lt__", asm3)
        self.assertIn("Counter___eq__", asm3)
        self.assertIn("Counter___ne__", asm3)
        self.assertIn("Counter___le__", asm3)
        self.assertIn("Counter___ge__", asm3)

        # 4. __getitem__ and __contains__
        code4 = '''class Person:
    def __init__(self, name, age):
        self.__name = name
        self.__age = age

    def __getitem__(self, prop):
        if prop == "name": return self.__name
        elif prop == "age": return self.__age
        return None

    def __contains__(self, prop):
        if prop == "name" or prop == "age": return True
        return False

tom = Person("Tom", 39)
print("Name:", tom["name"])
print("Age:", tom["age"])
print("Id:", tom["id"])
print("name" in tom)
print("id" in tom)
'''
        asm4 = generate_asm(code4)
        self.assertIn("Person___getitem__", asm4)
        self.assertIn("Person___contains__", asm4)

    def test_7_8_abstract_classes(self):
        # 1. Instantiating abstract class directly raises TypeError
        code_err = '''import abc
class Shape(abc.ABC):
    @abc.abstractmethod
    def area(self): pass

shape = Shape()
'''
        with self.assertRaises(TypeError) as ctx:
            generate_asm(code_err)
        self.assertIn("Can't instantiate abstract class Shape", str(ctx.exception))

        # 2. Concrete subclasses Rectangle and Circle + polymorphic print_area + abstract class __init__
        code = '''import abc
class Shape(abc.ABC):
    def __init__(self, x, y):
        self.x = x
        self.y = y

    @abc.abstractmethod
    def area(self): pass

    def print_point(self):
        print("X:", self.x, "\\tY:", self.y)

class Rectangle(Shape):
    def __init__(self, x, y, width, height):
        super().__init__(x, y)
        self.width = width
        self.height = height

    def area(self): return self.width * self.height

class Circle(Shape):
    def __init__(self, r):
        self.radius = r

    def area(self): return self.radius * self.radius * 3.14

def print_area(shape):
    print("Area:", shape.area())

rect = Rectangle(10, 20, 100, 100)
rect.print_point()
circle = Circle(30)
print_area(rect)
print_area(circle)
'''
        asm = generate_asm(code)
        self.assertIn("Rectangle_area", asm)
        self.assertIn("Circle_area", asm)
        self.assertIn("Rectangle_print_point", asm)

    def test_full_chapter3_nasm_binary_compilation(self):
        """Compile all Chapter 3 OOP features end-to-end into an x86 binary with NASM."""
        code = '''import abc

class Person:
    type = "Person"
    default_name = "Undefined"

    def __init__(self, name, age=22):
        if name:
            self.__name = name
        else:
            self.__name = Person.default_name
        self.__age = age

    @property
    def name(self):
        return self.__name

    @property
    def age(self):
        return self.__age

    @age.setter
    def age(self, age):
        if 0 < age < 110:
            self.__age = age
        else:
            print("Invalid age")

    @staticmethod
    def print_type():
        print(Person.type)

    def display_info(self):
        print(f"Name: {self.__name}  Age: {self.__age}")

    def __getitem__(self, prop):
        if prop == "name": return self.__name
        elif prop == "age": return self.__age
        return None

    def __contains__(self, prop):
        if prop == "name" or prop == "age": return True
        return False

    def __str__(self):
        return f"Name: {self.__name}  Age: {self.__age}"

class Employee(Person):
    def __init__(self, name, company):
        super().__init__(name)
        self.company = company

    def display_info(self):
        super().display_info()
        print(f"Company: {self.company}")

    def work(self):
        print(f"{self.name} works")

class Student(Person):
    def study(self):
        print(f"{self.name} studies")

class WorkingStudent(Employee, Student):
    pass

def act(person):
    if isinstance(person, Student):
        person.study()
    elif isinstance(person, Employee):
        person.work()

class Counter:
    def __init__(self, value):
        self.value = value

    def __add__(self, other):
        return Counter(self.value + other.value)

    def __bool__(self):
        return self.value > 0

    def __gt__(self, other):
        return self.value > other.value

    def __lt__(self, other):
        return self.value < other.value

    def __eq__(self, other):
        return self.value == other.value

    def __ne__(self, other):
        return not (self == other)

class Shape(abc.ABC):
    def __init__(self, x, y):
        self.x = x
        self.y = y

    @abc.abstractmethod
    def area(self): pass

    def print_point(self):
        print("X:", self.x, "Y:", self.y)

class Rectangle(Shape):
    def __init__(self, x, y, w, h):
        super().__init__(x, y)
        self.width = w
        self.height = h

    def area(self): return self.width * self.height

class Circle(Shape):
    def __init__(self, r):
        self.radius = r

    def area(self): return self.radius * self.radius * 3.14

def print_area(shape):
    print("Area:", shape.area())

tom = Employee("Tom", "Microsoft")
tom.age = 25
tom.display_info()
print(tom)
print(tom["name"])
print(tom["age"])
print(tom["id"])
print("name" in tom)
print("id" in tom)
Person.print_type()

ws = WorkingStudent("Bob", "Google")
ws.work()
ws.study()
act(tom)
act(ws)

c1 = Counter(2)
c2 = Counter(3)
c3 = c1 + c2
print(c3.value)
while(c1):
    print(c1.value)
    c1.value -= 1
if c2 > c1:
    print("c2 > c1")
print(c1 != c2)

rect = Rectangle(10, 20, 30, 50)
rect.print_point()
circ = Circle(30)
print_area(rect)
print_area(circ)
'''
        with tempfile.TemporaryDirectory() as tmpdir:
            src_path = os.path.join(tmpdir, "chapter3.tns")
            asm_path = os.path.join(tmpdir, "chapter3.asm")
            out_path = os.path.join(tmpdir, "chapter3.bin")
            with open(src_path, "w", encoding="utf-8") as f:
                f.write(code)
            compiler = TensorLangCompiler(opt_level=1)
            compiler.compile(src_path, output_asm=asm_path, output_bin=out_path)
            self.assertTrue(os.path.exists(out_path))
            self.assertGreater(os.path.getsize(out_path), 0)


if __name__ == "__main__":
    unittest.main()
