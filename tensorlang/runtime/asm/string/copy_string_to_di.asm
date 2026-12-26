copy_string_to_di:
    lodsb
    stosb
    or al, al
    jnz copy_string_to_di
    dec di            ; point back to null terminator (if needed)
    ret
