compute_root_params:
  push ax
  push dx
  mov al, [bpb_num_fats]
  xor ah, ah
  mul word [bpb_sectors_per_fat]
  add ax, [bpb_reserved_sectors]
  mov [root_start], ax

  mov ax, 32
  mul word [bpb_root_entries]
  add ax, [bpb_bytes_per_sector]
  dec ax
  xor dx, dx
  div word [bpb_bytes_per_sector]
  mov [root_size], ax

  mov ax, [root_start]
  add ax, [root_size]
  mov [data_sector], ax

  pop dx
  pop ax
  ret
