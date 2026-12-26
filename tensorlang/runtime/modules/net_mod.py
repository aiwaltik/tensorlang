# tensorlang/runtime/modules/net_mod.py
from tensorlang.ast import Variable

def register_module(registry):
    # =====================================================================
    # NET (Networking & Internet Subsystem — NE2000 ISA / ARP / IPv4 / ICMP / DNS)
    # =====================================================================

    # net.init() -> int
    # Описание: Инициализирует сетевую карту NE2000 ISA (базовый порт 0x300), считывает MAC-адрес из PROM и выполняет ARP-разрешение шлюза.
    # Возвращает: int — 1 если сетевая карта успешно инициализирована, 0 при ошибке.
    # Пример:
    #   ok = net.init()
    @registry.register('net', 'init', 'number', ['net_init', 'net_data', 'net_send_frame', 'net_recv_frame', 'net_arp_gateway'])
    def gen_net_init(ctx, args, is_stmt):
        """
        net.init() -> int
        Описание: Инициализирует сетевую карту NE2000 ISA (базовый порт 0x300), считывает MAC-адрес из PROM и выполняет ARP-разрешение шлюза.
        Возвращает: int — 1 если сетевая карта успешно инициализирована, 0 при ошибке.
        Пример:
        ok = net.init()
        """
        ctx.parent.asm_code.append("    call net_init")
        return "ax"

    # net.ping(host: str) -> None
    # Описание: Разрешает доменное имя или IPv4-адрес, отправляет серию ICMP Echo Request пакетов и выводит статистику ответов на экран.
    # Параметры:
    #   - host: Доменное имя (например, "google.com") или IPv4-адрес ("8.8.8.8").
    # Возвращает: None
    # Пример:
    #   net.ping("8.8.8.8")
    @registry.register('net', 'ping', 'none', ['net_ping', 'net_init', 'net_data', 'net_send_frame', 'net_recv_frame', 'net_calc_checksum', 'net_arp_gateway', 'net_dns_resolve', 'net_parse_ip_str', 'net_format_ip', 'print_string', 'print_string_no_newline', 'print_char', 'print_number', 'print_newline'])
    def gen_net_ping(ctx, args, is_stmt):
        """
        net.ping(host: str) -> None
        Описание: Разрешает доменное имя или IPv4-адрес, отправляет серию ICMP Echo Request пакетов и выводит статистику ответов на экран.
        Параметры:
        - host: Доменное имя (например, "google.com") или IPv4-адрес ("8.8.8.8").
        Возвращает: None
        Пример:
        net.ping("8.8.8.8")
        """
        ctx._load_string_arg(args[0], 'si')
        ctx.parent.asm_code.append("    call net_ping_proc")
        return "none"

    # net.resolve(hostname: str) -> str
    # Описание: Выполняет UDP DNS-запрос к DNS-серверу (10.0.2.3) для преобразования доменного имени в строку IPv4-адреса.
    # Параметры:
    #   - hostname: Доменное имя узла (например, "example.com").
    # Возвращает: str — строка с IPv4-адресом узла.
    # Пример:
    #   addr = net.resolve("example.com")
    @registry.register('net', 'resolve', 'string', ['net_resolve', 'net_init', 'net_data', 'net_send_frame', 'net_recv_frame', 'net_calc_checksum', 'net_arp_gateway', 'net_dns_resolve', 'net_parse_ip_str', 'net_format_ip'])
    def gen_net_resolve(ctx, args, is_stmt):
        """
        net.resolve(hostname: str) -> str
        Описание: Выполняет UDP DNS-запрос к DNS-серверу (10.0.2.3) для преобразования доменного имени в строку IPv4-адреса.
        Параметры:
        - hostname: Доменное имя узла (например, "example.com").
        Возвращает: str — строка с IPv4-адресом узла.
        Пример:
        addr = net.resolve("example.com")
        """
        ctx._load_string_arg(args[0], 'si')
        ctx.parent.asm_code.append("    call net_resolve_proc")
        return "si"

    # net.ip() -> str
    # Описание: Возвращает текущий локальный IPv4-адрес сетевого интерфейса LamaOS (по умолчанию "10.0.2.15").
    # Возвращает: str — строка локального IPv4-адреса.
    # Пример:
    #   print(net.ip())
    @registry.register('net', 'ip', 'string', ['net_get_ip', 'net_data', 'net_format_ip'])
    def gen_net_ip(ctx, args, is_stmt):
        """
        net.ip() -> str
        Описание: Возвращает текущий локальный IPv4-адрес сетевого интерфейса LamaOS (по умолчанию "10.0.2.15").
        Возвращает: str — строка локального IPv4-адреса.
        Пример:
        print(net.ip())
        """
        ctx.parent.asm_code.append("    call net_get_ip_proc")
        return "si"

    # net.mac() -> str
    # Описание: Возвращает аппаратный MAC-адрес сетевой карты NE2000 в формате "XX:XX:XX:XX:XX:XX".
    # Возвращает: str — строка MAC-адреса.
    # Пример:
    #   print(net.mac())
    @registry.register('net', 'mac', 'string', ['net_get_mac', 'net_data'])
    def gen_net_mac(ctx, args, is_stmt):
        """
        net.mac() -> str
        Описание: Возвращает аппаратный MAC-адрес сетевой карты NE2000 в формате "XX:XX:XX:XX:XX:XX".
        Возвращает: str — строка MAC-адреса.
        Пример:
        print(net.mac())
        """
        ctx.parent.asm_code.append("    call net_get_mac_proc")
        return "si"
