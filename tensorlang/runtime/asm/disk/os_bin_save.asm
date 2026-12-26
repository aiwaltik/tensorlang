os_bin_save:
    pusha
    mov word [os_write.is_binary_mode], 1
    mov [os_write.file_name_ptr], si
    mov word [os_write.data_ptr], os_bin_buffer
    mov cx, [os_bin_count]
    mov [os_write.data_len], cx
    mov [os_write.data_len_orig], cx
    jmp os_write.start_common
