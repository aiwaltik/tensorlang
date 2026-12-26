init_disk_params:
  push ax
  push si
  push es                  ; сохраняем текущий ES (0x1000)
  xor ax, ax
  mov es, ax               ; ES = 0 для доступа к загрузчику
  mov si, 0x7C00
  mov ax, [es:si+0x0B]     ; читаем через ES
  mov [bpb_bytes_per_sector], ax
  mov al, [es:si+0x0D]
  mov [bpb_sectors_per_cluster], al
  mov ax, [es:si+0x0E]
  mov [bpb_reserved_sectors], ax
  mov al, [es:si+0x10]
  mov [bpb_num_fats], al
  mov ax, [es:si+0x16]
  mov [bpb_sectors_per_fat], ax
  mov ax, [es:si+0x11]
  mov [bpb_root_entries], ax
  mov ax, [es:si+0x18]
  mov [bpb_sectors_per_track], ax
  mov ax, [es:si+0x1A]
  mov [bpb_num_heads], ax
  mov al, [es:si+0x24]
  mov [bpb_drive_number], al
  pop es                   ; восстанавливаем ES
  pop si
  pop ax
  ret
