from helper import format_name


def greeting(first, last):
    return "Hello, " + format_name(first, last) + "!"


if __name__ == "__main__":
    print(greeting("Ada", "Lovelace"))
