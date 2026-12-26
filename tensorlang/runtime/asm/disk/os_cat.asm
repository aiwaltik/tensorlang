os_cat:
    ; Вход: si = указатель на имя файла (ASCIIZ)
    ; Выход: cat_buffer содержит содержимое файла + завершающий 0
    pusha
    ; ---- преобразуем имя в 8.3 ----
    mov di, cat_filename_buffer
    mov cx, 11
    mov al, ' '
    rep stosb                               ; заполняем пробелами
    mov di, cat_filename_buffer
    mov cx, 8                                ; максимум 8 для имени
.copy_name:
    lodsb
    cmp al, 0
    je .name_done
    cmp al, '.'
    je .found_dot
    stosb
    loop .copy_name
.skip_to_dot_or_end:
    lodsb
    cmp al, 0
    je .name_done
    cmp al, '.'
    jne .skip_to_dot_or_end
.found_dot:
    mov di, cat_filename_buffer + 8
    mov cx, 3
.copy_ext:
    lodsb
    cmp al, 0
    je .name_done
    stosb
    loop .copy_ext
.name_done:
    ; ---- поиск файла в корневом каталоге ----
    mov ax, [root_start]
    mov [.current_sector], ax
    mov dx, [root_size]
    mov [.sectors_left], dx

.find_file:
    cmp word [.sectors_left], 0
    je .not_found
    mov ax, [.current_sector]
    call read_sector
    mov bx, 0
    mov cx, 16
.scan_entry:
    ; сравниваем первые 11 байт
    mov si, cat_filename_buffer
    mov di, os_temp_buffer
    add di, bx
    push cx
    mov cx, 11
    repe cmpsb
    pop cx
    je .found_file
    add bx, 32
    loop .scan_entry
    inc word [.current_sector]
    dec word [.sectors_left]
    jmp .find_file

.not_found:
    ; файл не найден – очищаем буфер
    mov byte [cat_buffer], 0
    jmp .done

.found_file:
    ; bx указывает на запись в os_temp_buffer
    ; получаем размер файла
    mov ax, [os_temp_buffer + bx + 28]
    mov [.file_size], ax
    ; получаем первый кластер
    mov ax, [os_temp_buffer + bx + 26]
    mov [.cluster], ax
    cmp ax, 0
    je .empty_file
    ; загружаем FAT
    call load_fat
    ; вычисляем начало данных
    mov ax, [root_start]
    add ax, [root_size]
    mov [data_sector], ax
    ; читаем кластеры в cat_buffer
    mov di, cat_buffer
.read_cluster:
    cmp word [.cluster], 0xFF8
    jae .read_done
    ; LBA = data_sector + (cluster-2) * sectors_per_cluster
    mov ax, [.cluster]
    sub ax, 2
    xor cx, cx
    mov cl, [bpb_sectors_per_cluster]
    mul cx
    add ax, [data_sector]
    ; читаем один сектор (предполагаем sectors_per_cluster = 1)
    push di
    call read_sector
    pop di
    ; копируем из os_temp_buffer в cat_buffer
    push si
    push cx
    mov si, os_temp_buffer
    mov cx, 512
    rep movsb
    pop cx
    pop si
    ; получаем следующий кластер
    mov ax, [.cluster]
    call get_next_cluster
    mov [.cluster], ax
    ; проверка на переполнение буфера (макс. 4096 байта)
    mov ax, di
    sub ax, cat_buffer
    cmp ax, 4096
    jl .read_cluster
.read_done:
    ; завершающий ноль точно по размеру файла!
    mov di, cat_buffer
    add di, [.file_size]
    mov byte [di], 0
    jmp .done
.empty_file:
    mov byte [cat_buffer], 0
.done:
    popa
    mov si, cat_buffer
    mov ax, cat_buffer                 ; ВОЗВРАЩАЕМ AX И SI ПОСЛЕ popa!
    ret

.current_sector: dw 0
.sectors_left:   dw 0
.cluster:        dw 0
.file_size:      dw 0
