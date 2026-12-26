[bits 16]
[org 0x7C00]

; FAT12 BPB
jmp short start
nop

bpb_oem:                db 'LAMAOS50'
bpb_bytes_per_sector:   dw 512
bpb_sectors_per_cluster:db 1
bpb_reserved_sectors:   dw 1
bpb_num_fats:           db 2
bpb_root_entries:       dw 224
bpb_total_sectors:      dw 2880
bpb_media_descriptor:   db 0xF0
bpb_sectors_per_fat:    dw 9
bpb_sectors_per_track:  dw 18
bpb_num_heads:          dw 2
bpb_hidden_sectors:     dd 0
bpb_large_sectors:      dd 0

; Extended BPB
ebs_drive_number:       db 0
ebs_reserved:           db 0
ebs_signature:          db 0x29
ebs_volume_id:          dd 0x504C4D4F
ebs_volume_label:       db 'LAMAOS_V5  '
ebs_filesystem:         db 'FAT12   '

; Bootloader
start:
    cli
    cld
    xor ax, ax
    mov ds, ax
    mov es, ax
    mov ss, ax
    mov sp, 0x7C00          ; временный стек для начальных операций
    sti
    mov [ebs_drive_number], dl

    mov si, msg_loading
    call print_string

    ; Вычисление начала корневого каталога
    mov al, [bpb_num_fats]
    xor ah, ah
    mul word [bpb_sectors_per_fat]
    add ax, [bpb_reserved_sectors]
    mov [root_start], ax

    ; Вычисление размера корневого каталога в секторах
    mov ax, 32
    mul word [bpb_root_entries]
    add ax, [bpb_bytes_per_sector]
    dec ax
    xor dx, dx
    div word [bpb_bytes_per_sector]
    mov [root_size], ax

    ; Загрузка корневого каталога в 0x7E00
    mov bx, 0x7E00
    mov ax, [root_start]
    mov cx, [root_size]
    call read_sectors

    ; Поиск файла KERNEL.BIN (только обычные файлы, без меток тома/каталогов)
    mov cx, [bpb_root_entries]
    mov di, 0x7E00
.search_loop:
    cmp byte [di], 0
    je .not_found
    cmp byte [di], 0xE5
    je .next_entry
    test byte [di + 11], 0x18
    jnz .next_entry
    push cx
    mov cx, 11
    mov si, kernel_name
    push di
    repe cmpsb
    pop di
    pop cx
    je .found_file
.next_entry:
    add di, 32
    loop .search_loop

.not_found:
    mov si, msg_not_found
    call print_string
    jmp $

.found_file:
    mov ax, [di + 0x1A]          ; первый кластер файла
    mov [cluster], ax

    ; Загрузка FAT в 0x2000:0
    mov ax, [bpb_reserved_sectors]
    mov bx, 0x2000
    mov es, bx
    xor bx, bx
    mov cx, [bpb_sectors_per_fat]
    call read_sectors

    ; Вычисление начала области данных
    mov ax, [root_start]
    add ax, [root_size]
    mov [data_sector], ax

    ; Задаем физический адрес 0x8000 через сегмент (0x0800:0x0000)
    mov ax, 0x1000  
    mov es, ax
    xor bx, bx
.load_cluster:
    ; LBA = data_sector + (cluster - 2) * sectors_per_cluster
    mov ax, [cluster]
    sub ax, 2
    xor cx, cx
    mov cl, [bpb_sectors_per_cluster]
    mul cx
    add ax, [data_sector]
    mov cx, 1
    call read_sectors

    ; Вместо увеличения смещения BX, двигаем сегмент ES вперед
    ; 512 байт = 32 параграфа (0x0020)
    mov ax, es
    add ax, 0x0020
    mov es, ax

    mov ax, [cluster]
    call get_next_cluster
    mov [cluster], ax
    cmp ax, 0xFF8
    jb .load_cluster

    ; --- ВОТ ЭТИ СТРОКИ БЫЛИ УТЕРЯНЫ ---
    mov si, msg_success
    call print_string
    jmp 0x1000:0x0000

; read_sectors — чтение секторов с диска (CHS) с 3 попытками и сбросом FDC
read_sectors:
    push ax
    push bx
    push cx
    push dx
    push si
    push di
    push bp

    mov si, ax          ; LBA
    mov di, cx          ; count
.read_loop:
    mov bp, 3           ; до 3 попыток чтения сектора
.retry_sector:
    mov ax, si
    xor dx, dx
    div word [bpb_sectors_per_track]
    inc dx
    mov cx, dx          ; сектор
    xor dx, dx
    div word [bpb_num_heads]
    mov dh, dl          ; головка
    mov ch, al          ; цилиндр (младшие 8 бит)
    shl ah, 6
    or cl, ah           ; сектор + старшие биты цилиндра

    mov dl, [ebs_drive_number]
    mov ax, 0x0201
    int 0x13
    jnc .sector_ok

    xor ax, ax          ; AH=00h: сброс контроллера НГМД перед повтором
    mov dl, [ebs_drive_number]
    int 0x13
    dec bp
    jnz .retry_sector
    jmp .disk_error

.sector_ok:
    add bx, [bpb_bytes_per_sector]
    inc si
    dec di
    jnz .read_loop

    pop bp
    pop di
    pop si
    pop dx
    pop cx
    pop bx
    pop ax
    ret

.disk_error:
    mov si, msg_disk_error
    call print_string
    jmp $

; get_next_cluster — получение следующего кластера из FAT12
get_next_cluster:
    push bx
    push cx
    push dx
    push si
    push ds

    push ax
    mov bx, 0x2000
    mov ds, bx
    pop bx              ; bx = текущий кластер

    ; смещение = cluster * 3 / 2
    mov ax, bx
    shl ax, 1
    add ax, bx
    shr ax, 1
    mov si, ax

    mov ax, [si]        ; читаем слово из FAT

    test bl, 1
    jz .even
.odd:
    shr ax, 4
    jmp .done
.even:
    and ax, 0x0FFF
.done:
    pop ds
    pop si
    pop dx
    pop cx
    pop bx
    ret

; print_string — вывод строки через BIOS
print_string:
    push ax
    push si
    mov ah, 0x0E
.loop:
    lodsb
    test al, al
    jz .done
    int 0x10
    jmp .loop
.done:
    pop si
    pop ax
    ret

; Данные
msg_loading:        db 'Loading OS...', 0x0D, 0x0A, 0
msg_not_found:      db 'No KERNEL!', 0x0D, 0x0A, 0
msg_disk_error:     db 'Disk error!', 0x0D, 0x0A, 0
msg_success:        db 'OK', 0x0D, 0x0A, 0
kernel_name:        db 'KERNEL  BIN'

root_start:         dw 0
root_size:          dw 0
data_sector:        dw 0
cluster:            dw 0

times 510-($-$$) db 0
dw 0xAA55