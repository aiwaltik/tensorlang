; Запись строки в файл
; Вход:  si = указатель на имя файла (ASCIIZ)
;        di = указатель на данные для записи (ASCIIZ)
; Выход: ax = количество записанных байт (0 при ошибке)
os_write:
    pusha
    mov word [.is_binary_mode], 0
    mov [.file_name_ptr], si
    mov [.data_ptr], di
    jmp .start_common

.start_common:
    ; ---- преобразуем имя в формат 8.3 ----
    mov di, touch_name_buffer
    mov cx, 11
    mov al, ' '
    rep stosb                   ; заполняем пробелами
    mov si, [.file_name_ptr]
    mov di, touch_name_buffer
    mov cx, 8
.copy_name:
    lodsb
    cmp al, 0
    je .name_done
    cmp al, '.'
    je .found_dot
    cmp al, 'a'
    jb .w_nl1
    cmp al, 'z'
    ja .w_nl1
    sub al, 32
.w_nl1:
    stosb
    loop .copy_name
.skip_to_dot_or_end:
    lodsb
    cmp al, 0
    je .name_done
    cmp al, '.'
    jne .skip_to_dot_or_end
.found_dot:
    mov di, touch_name_buffer + 8
    mov cx, 3
.copy_ext:
    lodsb
    cmp al, 0
    je .name_done
    cmp al, 'a'
    jb .w_nl2
    cmp al, 'z'
    ja .w_nl2
    sub al, 32
.w_nl2:
    stosb
    loop .copy_ext
.name_done:
    cmp word [.is_binary_mode], 1
    jne .not_bin_ext
    mov byte [touch_name_buffer + 8], 'B'
    mov byte [touch_name_buffer + 9], 'I'
    mov byte [touch_name_buffer + 10], 'N'
.not_bin_ext:

    ; ---- ищем файл в корневом каталоге ----
    call find_file_in_root       ; возвращает:
                                ;   if found: CY=0, ax = сектор, bx = смещение
                                ;   if not found: CY=1
    jnc .file_found

    ; ---- файл не найден – создаём новый (пустой) ----
    call create_empty_file       ; используем os_touch-подобный код
    jc .error                    ; ошибка создания
    ; теперь файл создан, нужно снова найти его, чтобы получить запись
    call find_file_in_root
    jc .error                    ; если опять не найден – ошибка

.file_found:
    ; ax = сектор каталога, bx = смещение в секторе
    mov [.dir_sector], ax
    mov [.dir_offset], bx

    ; ---- читаем запись каталога в os_temp_buffer ----
    mov ax, [.dir_sector]
    call read_sector
    ; теперь в os_temp_buffer лежит сектор, а bx указывает на запись
    mov si, os_temp_buffer
    add si, bx
    ; si указывает на начало записи

    ; ---- получаем первый кластер и размер ----
    mov ax, [si+26]              ; первый кластер
    mov [.first_cluster], ax
    mov cx, [si+28]               ; младшее слово размера
    mov dx, [si+30]               ; старшее слово размера (FAT12 – только младшее)
    mov [.file_size], cx

    ; ---- определяем длину данных для записи ----
    cmp word [.is_binary_mode], 1
    je .skip_len_calc
    mov si, [.data_ptr]
    call len_string
    mov [.data_len], ax           ; сохраняем длину
    mov [.data_len_orig], ax
.skip_len_calc:
    mov cx, [.data_len_orig]
    ; вычисляем необходимое количество кластеров
    add cx, 511
    shr cx, 9                    ; cx = (len+511)/512
    mov [.clusters_needed], cx

    ; ---- загружаем FAT ----
    call load_fat

    ; ---- если первый кластер = 0, выделяем новую цепочку ----
    cmp word [.first_cluster], 0
    jne .have_clusters

    ; выделяем первый кластер
    call find_free_cluster
    cmp ax, 0
    je .error
    mov [.first_cluster], ax
    mov [.current_cluster], ax
    mov bx, ax
    ; устанавливаем его как последний (временно)
    call mark_cluster_as_last    ; установит 0xFFF в FAT для этого кластера
    mov word [.fat_modified], 1
    dec word [.clusters_needed]   ; один уже выделили
    jmp .allocate_more

.have_clusters:
    ; проходим по существующей цепочке, считаем кластеры
    mov ax, [.first_cluster]
    mov [.current_cluster], ax
    xor cx, cx
.count_chain:
    inc cx
    call get_next_cluster
    cmp ax, 0xFF8
    jae .chain_counted
    mov [.current_cluster], ax
    jmp .count_chain
.chain_counted:
    ; cx = сколько кластеров уже есть
    cmp cx, [.clusters_needed]
    jae .enough_clusters
    ; нужно выделить недостающие
    sub [.clusters_needed], cx

.allocate_more:
    ; выделяем недостающие кластеры, начиная с последнего в цепочке
    ; для простоты будем выделять по одному и связывать
    mov ax, [.current_cluster]    ; последний существующий кластер
.alloc_loop:
    cmp word [.clusters_needed], 0
    je .allocation_done
    call find_free_cluster
    cmp ax, 0
    je .error
    mov bx, ax
    mov ax, [.current_cluster]
    ; связываем предыдущий кластер с новым
    call update_fat_entry         ; обновить запись предыдущего кластера, чтобы указывал на bx
    mov word [.fat_modified], 1
    mov ax, bx
    call mark_cluster_as_last
    mov [.current_cluster], bx
    dec word [.clusters_needed]
    jmp .alloc_loop

.allocation_done:
.enough_clusters:

    ; ---- теперь записываем данные по кластерам ----
    mov ax, [.first_cluster]
    mov [.cluster], ax
    mov si, [.data_ptr]
    mov cx, [.data_len]

.write_loop:
    cmp cx, 0
    je .write_done
    cmp word [.cluster], 0xFF8
    jae .write_done               ; не хватило кластеров – обрываем

    ; вычисляем LBA: data_sector + (cluster-2)*sectors_per_cluster
    mov ax, [.cluster]
    sub ax, 2
    xor dx, dx
    mov dl, [bpb_sectors_per_cluster]
    mul dx
    add ax, [data_sector]
    mov [.lba], ax

    ; читаем сектор в os_temp_buffer
    call read_sector

    ; копируем данные из si в os_temp_buffer (не более 512 байт)
    mov di, os_temp_buffer
    mov bx, cx
    cmp bx, 512
    jb .last_sector
    mov cx, 512
    jmp .copy
.last_sector:
    mov cx, bx
.copy:
    rep movsb
    cmp bx, 512
    jae .no_zero_fill
    mov cx, 512
    sub cx, bx
    mov al, 0
    rep stosb
.no_zero_fill:    ; записываем сектор обратно
    mov ax, [.lba]
    call write_sector

    ; уменьшаем остаток данных
    cmp word [.data_len], 512
    jbe .write_done
    sub word [.data_len], 512
    mov cx, [.data_len]

    ; переходим к следующему кластеру
    mov ax, [.cluster]
    call get_next_cluster
    mov [.cluster], ax
    jmp .write_loop

.write_done:

    ; ---- обновляем запись в каталоге ----
    mov ax, [.dir_sector]
    call read_sector               ; перечитываем сектор (на всякий случай)
    mov si, os_temp_buffer
    add si, [.dir_offset]
    ; обновляем размер файла
    mov ax, [.data_len_orig]       ; исходная длина данных
    mov [si+28], ax
    xor ax, ax
    mov [si+30], ax                ; старшее слово размера (0)
    ; если первый кластер изменился, обновляем
    mov ax, [.first_cluster]
    mov [si+26], ax
    ; записываем сектор обратно
    mov ax, [.dir_sector]
    call write_sector

    ; ---- если выделялись новые кластеры, записываем FAT ----
    cmp word [.fat_modified], 0
    je .skip_fat_write
    call write_fat_sectors
.skip_fat_write:

    ; возвращаем количество записанных байт
    mov ax, [.data_len_orig]
    jmp .return

.error:
    xor ax, ax

.return:
    mov [.result], ax              ; сохраняем ДО popa
    popa
    mov ax, [.result]              ; загружаем результат ПОСЛЕ popa
    ret

; ----- переменные (принадлежат os_write) -----
.is_binary_mode:  dw 0
.file_name_ptr:   dw 0
.data_ptr:        dw 0
.dir_sector:      dw 0
.dir_offset:      dw 0
.first_cluster:   dw 0
.current_cluster: dw 0
.cluster:         dw 0
.data_len:        dw 0
.data_len_orig:   dw 0
.clusters_needed: dw 0
.lba:             dw 0
.fat_modified:    dw 0
.file_size:       dw 0
.result:          dw 0

; ----- вспомогательные подпрограммы (встраиваемые) -----

find_file_in_root:
    ; ищет файл с именем из touch_name_buffer
    ; выход: CY=0 и ax=сектор, bx=смещение если найден; CY=1 если нет
    push cx
    push dx
    push si
    push di
    mov ax, [root_start]
    mov dx, [root_size]
.next_sector:
    cmp dx, 0
    je .not_found
    push ax
    push dx
    call read_sector
    pop dx
    pop ax
    mov bx, 0
    mov cx, 16
.scan:
    push cx
    mov si, touch_name_buffer
    mov di, os_temp_buffer
    add di, bx
    mov cx, 11
    repe cmpsb
    pop cx
    je .found
    add bx, 32
    loop .scan
    inc ax
    dec dx
    jmp .next_sector
.found:
    ; ax уже содержит номер сектора, bx – смещение
    clc
    jmp .done
.not_found:
    stc
.done:
    pop di
    pop si
    pop dx
    pop cx
    ret

create_empty_file:
    ; создаёт пустой файл с именем из touch_name_buffer
    ; выход: CY=0 при успехе, CY=1 при ошибке
    pusha
    mov ax, [root_start]
    mov [.current_sector], ax
    mov dx, [root_size]
    mov [.sectors_left], dx
.find_free:
    cmp word [.sectors_left], 0
    je .no_space
    mov ax, [.current_sector]
    call read_sector
    mov bx, 0
    mov cx, 16
.check_entry:
    mov al, [os_temp_buffer + bx]
    cmp al, 0x00
    je .found_free
    cmp al, 0xE5
    je .found_free
    add bx, 32
    loop .check_entry
    inc word [.current_sector]
    dec word [.sectors_left]
    jmp .find_free
.found_free:
    mov si, touch_name_buffer
    lea di, [os_temp_buffer + bx]
    mov cx, 11
    rep movsb
    mov byte [os_temp_buffer + bx + 11], 0x20
    mov word [os_temp_buffer + bx + 12], 0
    mov word [os_temp_buffer + bx + 14], 0
    mov word [os_temp_buffer + bx + 16], 0
    mov word [os_temp_buffer + bx + 18], 0
    mov word [os_temp_buffer + bx + 20], 0
    mov word [os_temp_buffer + bx + 22], 0
    mov word [os_temp_buffer + bx + 24], 0
    mov word [os_temp_buffer + bx + 26], 0
    mov dword [os_temp_buffer + bx + 28], 0
    mov ax, [.current_sector]
    call write_sector
    clc
    popa
    ret
.no_space:
    stc
    popa
    ret
.current_sector: dw 0
.sectors_left:   dw 0

mark_cluster_as_last:
    ; ax = номер кластера, устанавливает в FAT значение 0xFFF
    push bx
    push si
    ; вычисляем смещение в FAT
    mov bx, ax
    shl ax, 1
    add ax, bx
    shr ax, 1
    mov si, fat_buffer
    add si, ax
    test bl, 1
    jz .even
.odd:
    mov ax, [si]
    and ax, 0x000F
    or ax, 0xFFF0
    mov [si], ax
    jmp .done
.even:
    mov ax, [si]
    and ax, 0xF000
    or ax, 0x0FFF
    mov [si], ax
.done:
    pop si
    pop bx
    ret

update_fat_entry:
    ; ax = существующий кластер, bx = следующий кластер
    ; обновляет запись в FAT для кластера ax, чтобы указывала на bx
    push dx
    push cx
    push bx
    push ax
    push si
    ; вычисляем смещение для ax (ax * 3 / 2)
    mov dx, ax
    mov si, ax
    shl si, 1
    add si, dx
    shr si, 1
    add si, fat_buffer
    test dl, 1
    jz .even
.odd:
    ; для нечётного ax: старшие 12 бит слова [si] относятся к ax
    mov cx, [si]
    and cx, 0x000F               ; сохраняем младшие 4 бита (относятся к предыдущему кластеру)
    shl bx, 4                    ; bx сдвигаем на 4 бита влево
    or cx, bx
    mov [si], cx
    jmp .done
.even:
    ; для чётного ax: младшие 12 бит слова [si] относятся к ax
    mov cx, [si]
    and cx, 0xF000               ; сохраняем старшие 4 бита
    and bx, 0x0FFF
    or cx, bx                     ; bx содержит 12-битное значение
    mov [si], cx
.done:
    pop si
    pop ax
    pop bx
    pop cx
    pop dx
    ret
