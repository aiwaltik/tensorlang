# tests/unit/test_x86_seg_vm.py
"""
Comprehensive unit tests for `X86SegVM` (`X86AsmVM`) 1 MB Real-Mode Segmented VM
and `LamaOSVMMocks` (`INT 0x80`, `INT 0x81`, `INT 0x82`).
"""
import pytest

from tests.unit.lamaos_vm_mocks import (
    LamaOSVMMocks,
    SYS_CLI_ARGS,
    SYS_ENV,
    SYS_FS_DELETE,
    SYS_FS_EXISTS,
    SYS_FS_READ,
    SYS_FS_RENAME,
    SYS_FS_SIZE,
    SYS_FS_WRITE,
    SYS_GET_CMDLINE,
    SYS_IPC,
    SYS_KHEAP_ALLOC,
    SYS_KHEAP_FREE,
    SYS_KHEAP_USED,
    SYS_MCB_ALLOC,
    SYS_MCB_FREE,
    SYS_MCB_STAT,
    SYS_SET_CMDLINE,
    SYS_TICKS,
    SYS_TICKS32,
    SYS_TIMER,
    SYS_VFS_CHDIR,
    SYS_VFS_GETCWD,
    SYS_VFS_LISTDIR,
    SYS_VFS_MKDIR,
    SYS_VFS_RMDIR,
    SYSNET_DNS,
    SYSNET_HTTP_GET,
    SYSNET_HTTP_POST,
    SYSNET_PING,
    SYSNET_STATUS,
    SYSUI_CLEAR,
    SYSUI_DRAW_BUTTON,
    SYSUI_DRAW_RECT,
    SYSUI_DRAW_TEXT,
    SYSUI_DRAW_WINDOW,
    SYSUI_EVENT_COUNT,
    SYSUI_FLIP,
    SYSUI_INIT,
    SYSUI_POLL_EVENT,
    UI_EVT_KEY,
    UI_EVT_MOUSE_DOWN,
    UI_EVT_NONE,
)
from tests.unit.x86_asm_vm import X86AsmVM, X86SegVM


class TestX86SegVMCore:
    def test_01_1mb_memory_size_and_alias(self):
        assert X86SegVM is X86AsmVM
        vm = X86SegVM("nop\nretf")
        assert len(vm.mem) == 0x100000 == 1_048_576
        assert vm.phys_addr(0x1234, 0x0056) == 0x12396
        assert vm.phys_addr(0x3000, 0xFFFF) == 0x3FFFF
        # 20-bit Real-Mode wraparound at 1 MB boundary (A20 disabled style)
        assert vm.phys_addr(0xFFFF, 0x0010) == 0x00000

    def test_02_multi_segment_ds_ne_es_explicit_overrides(self):
        asm = """
        [BITS 16]
        [ORG 0x0000]
        main:
            mov word [0x0100], 0xAAAA       ; writes to DS:0x0100
            mov word [es:0x0100], 0xBBBB    ; writes to ES:0x0100
            mov ax, [0x0100]
            mov bx, [es:0x0100]
            mov cx, [cs:rom_const]          ; reads from CS:rom_const
            mov bp, 0x0100
            mov dx, [ds:bp]                 ; explicit DS: overrides BP's SS default
            retf
        section .data
        rom_const: dw 0xCAFE
        """
        vm = X86SegVM(asm, cs=0x1000, ds=0x2000, es=0x3000, ss=0x4000)
        vm.run()
        assert vm.regs['ax'] == 0xAAAA
        assert vm.regs['bx'] == 0xBBBB
        assert vm.regs['cx'] == 0xCAFE
        assert vm.regs['dx'] == 0xAAAA
        assert vm.read16(0x2000, 0x0100) == 0xAAAA
        assert vm.read16(0x3000, 0x0100) == 0xBBBB
        assert vm.read16(0x4000, 0x0100) == 0x0000

    def test_03_bp_and_sp_default_to_ss_segment(self):
        asm = """
        main:
            push bp
            mov bp, sp
            sub sp, 6
            mov word [bp - 2], 0x1122
            mov word [bp - 4], 0x3344
            mov bx, sp
            mov word [sp], 0x5566
            mov word [resp_buf], 0x7788     ; 'sp' inside label name must still use DS!
            mov ax, [bp - 2]
            mov cx, [bp - 4]
            mov dx, [sp]
            mov si, [es:bp - 2]             ; explicit ES: overrides BP default
            mov sp, bp
            pop bp
            retf
        section .data
        resp_buf: dw 0
        """
        vm = X86SegVM(asm, cs=0x1000, ds=0x2000, es=0x3000, ss=0x4000, sp=0xFF00)
        # Put a distinct marker in ES:(0xFEFE - 2 = 0xFEFC)
        vm.write16(0x3000, 0xFEFC, 0x99AA)
        vm.run()
        assert vm.regs['ax'] == 0x1122
        assert vm.regs['cx'] == 0x3344
        assert vm.regs['dx'] == 0x5566
        assert vm.regs['si'] == 0x99AA
        assert vm.regs['sp'] == 0xFF00
        # Verify stack frame actually landed in SS=0x4000 physical RAM
        assert vm.read16(0x4000, 0xFEFC) == 0x1122
        assert vm.read16(0x4000, 0xFEFA) == 0x3344
        # Verify `resp_buf` landed in DS=0x2000, not SS=0x4000
        assert vm.read16(0x2000, vm.data_addrs['resp_buf']) == 0x7788

    def test_04_string_ops_cross_segment_ds_si_to_es_di(self):
        asm = """
        main:
            cld
            ; Fill 4 words at ES:0x0200 with 0x5A5A
            mov di, 0x0200
            mov ax, 0x5A5A
            mov cx, 4
            rep stosw

            ; Copy 6 bytes from DS:0x0100 to ES:0x0300 via rep movsb
            mov si, 0x0100
            mov di, 0x0300
            mov cx, 6
            rep movsb

            ; Compare DS:0x0100 and ES:0x0300 via repe cmpsb
            mov si, 0x0100
            mov di, 0x0300
            mov cx, 6
            repe cmpsb
            mov bx, 0
            jne .mismatch
            mov bx, 1
        .mismatch:
            ; Test std backward lodsb/stosb
            std
            mov si, 0x0102
            mov di, 0x0402
            lodsb
            stosb
            lodsb
            stosb
            lodsb
            stosb
            cld
            retf
        """
        vm = X86SegVM(asm, cs=0x1000, ds=0x2500, es=0x3500, ss=0x4500)
        vm.write_bytes(0x2500, 0x0100, b"LamaOS")
        vm.run()
        assert vm.read_bytes(0x3500, 0x0200, 8) == b"\x5A\x5A" * 4
        assert vm.read_bytes(0x3500, 0x0300, 6) == b"LamaOS"
        assert vm.regs['bx'] == 1
        assert vm.read_bytes(0x3500, 0x0400, 3) == b"Lam"

    def test_05_org_directive_and_dollar_expressions(self):
        asm = """
        [BITS 16]
        [ORG 0x7C00]
        boot_entry:
            mov ax, boot_entry
            mov bx, magic_word
            mov cx, [magic_word]
            retf
        section .data
        pad: times 16 - ($ - $$) db 0x90
        magic_word: dw 0xAA55
        """
        vm = X86SegVM(asm)
        vm.run()
        assert vm.regs['ax'] == 0x7C00
        assert vm.regs['bx'] >= 0x7C10
        assert vm.regs['cx'] == 0xAA55

    def test_06_equ_constants_and_arithmetic_expressions(self):
        asm = """
        HDR_MAGIC equ 0x544C
        DOUBLE_SIZE equ _bss_size * 2
        MSG_LEN equ msg_end - msg

        main:
            mov ax, HDR_MAGIC
            mov bx, _bss_size
            mov cx, DOUBLE_SIZE
            mov dx, MSG_LEN
            retf

        section .data
        msg: db "TensorLang"
        msg_end:

        section .bss
        _bss_start:
        slot_a: resb 10
        slot_b: resw 3
        slot_c: resd 2
        _bss_end:

        _bss_size equ _bss_end - _bss_start
        """
        vm = X86SegVM(asm, cs=0x2000)
        vm.run()
        assert vm.regs['ax'] == 0x544C
        assert vm.regs['bx'] == 10 + 6 + 8  # 24 bytes
        assert vm.regs['cx'] == 48
        assert vm.regs['dx'] == 10

    def test_07_sections_text_data_bss_and_alignb(self):
        asm = """
        main:
            mov ax, [init_val]
            mov bx, aligned_buf
            retf

        section .data
        init_val: dw 0x4242

        section .bss
        _bss_start:
        unaligned_byte: resb 3
        alignb 16
        aligned_buf: resb 32
        _bss_end:
        """
        vm = X86SegVM(asm, cs=0x2000)
        vm.run()
        assert vm.regs['ax'] == 0x4242
        assert (vm.regs['bx'] % 16) == 0
        assert vm.data_addrs['_bss_end'] - vm.data_addrs['aligned_buf'] == 32
        assert vm.data_addrs['_bss_start'] >= vm.data_addrs['init_val'] + 2

    def test_08_tlx1_binary_header_and_bss_zeroing(self):
        asm = """
        [BITS 16]
        [ORG 0x0000]
            jmp short _tlx_start
            db 'TLX1'
            dw _bss_start
            dw _bss_end

        _tlx_start:
            push cs
            pop ds
            push cs
            pop es
            cld
            mov di, _bss_start
            mov cx, _bss_size
            xor al, al
            rep stosb

        main:
            mov ax, [bss_counter]
            mov bx, [bss_array + 4]
            mov cx, [kept_data]
            inc word [bss_counter]
            mov dx, [bss_counter]
            retf

        section .data
        kept_data: dw 0xBEEF

        section .bss
        _bss_start:
        bss_counter: resw 1
        bss_array: resb 16
        _bss_end:
        _bss_size equ _bss_end - _bss_start
        """
        vm = X86SegVM(asm, cs=0x3000, ds=0x0000, es=0x0000, ss=0x4000)
        hdr = vm.parse_tlx_header(0x3000, 0)
        assert hdr is not None
        assert hdr['jmp_opcode'] == 0xEB
        assert hdr['bss_start'] == vm.data_addrs['_bss_start']
        assert hdr['bss_word2'] == vm.data_addrs['_bss_end']
        assert vm.read_bytes(0x3000, 2, 4) == b"TLX1"

        # Dirty-fill the entire .bss range before execution to prove _tlx_start zeroes it
        bss_len = vm.data_addrs['_bss_end'] - vm.data_addrs['_bss_start']
        assert bss_len == 18
        vm.write_bytes(0x3000, vm.data_addrs['_bss_start'], b"\xAA" * bss_len)

        vm.run()
        assert vm.regs['ds'] == 0x3000
        assert vm.regs['es'] == 0x3000
        assert vm.regs['ax'] == 0x0000
        assert vm.regs['bx'] == 0x0000
        assert vm.regs['cx'] == 0xBEEF
        assert vm.regs['dx'] == 0x0001

    def test_09_32bit_adc_and_sbb_multiword_math(self):
        asm = """
        main:
            ; Compute 0x0002_FFFF + 0x0003_0002 = 0x0006_0001 in CX:BX
            mov bx, 0xFFFF
            mov cx, 0x0002
            add bx, 0x0002
            adc cx, 0x0003

            ; Compute 0x1000_0000 - 0x0001_0000 with borrow (0x1000_0000 - 0x0000_FFFF - 0 = 0x0FFF_0001)
            ; Specifically test edge case: sub 0 - 1 -> CF=1, then sbb 0x1000 - 0xFFFF - CF(1) = 0x1000 with CF=1!
            xor ax, ax
            mov dx, 0x1000
            sub ax, 1               ; AX = 0xFFFF, CF = 1
            sbb dx, 0xFFFF          ; DX = 0x1000 - 0xFFFF - 1 = 0x1000, CF MUST be 1!
            mov si, 0
            jnc .no_borrow
            mov si, 1
        .no_borrow:
            retf
        """
        vm = X86SegVM(asm)
        vm.run()
        assert ((vm.regs['cx'] << 16) | vm.regs['bx']) == 0x00060001
        assert vm.regs['ax'] == 0xFFFF
        assert vm.regs['dx'] == 0x1000
        assert vm.regs['si'] == 1

    def test_10_unsigned_div_8bit_and_16bit_dx_ax(self):
        asm = """
        main:
            ; 8-bit: 253 / 10 -> AL = 25, AH = 3
            mov ax, 253
            mov bl, 10
            div bl
            mov cx, ax

            ; 16-bit: 0x0005_4321 (344,865) / 1000 -> AX = 344, DX = 865
            mov dx, 0x0005
            mov ax, 0x4321
            mov bx, 1000
            div bx
            retf
        """
        vm = X86SegVM(asm)
        vm.run()
        assert (vm.regs['cx'] & 0xFF) == 25
        assert ((vm.regs['cx'] >> 8) & 0xFF) == 3
        assert vm.regs['ax'] == 344
        assert vm.regs['dx'] == 865

        vm_zero = X86SegVM("main:\n mov ax, 10\n xor bx, bx\n div bx\n retf")
        with pytest.raises(ZeroDivisionError):
            vm_zero.run()

    def test_11_signed_idiv_mul_imul_cbw_cwd(self):
        asm = """
        main:
            ; cbw + 8-bit idiv: -45 / 7 -> q = -6 (0xFA), r = -3 (0xFD)
            mov al, -45
            cbw
            mov bl, 7
            idiv bl
            mov si, ax

            ; cwd + 16-bit idiv: -1003 / 10 -> AX = -100 (0xFF9C), DX = -3 (0xFFFD)
            mov ax, -1003
            cwd
            mov bx, 10
            idiv bx
            mov di, ax
            mov bp, dx

            ; 16-bit mul: 60000 * 4 = 240000 (0x0003_A980)
            mov ax, 60000
            mov cx, 4
            mul cx
            ; Save DX:AX into [res_lo], [res_hi]
            mov [res_lo], ax
            mov [res_hi], dx

            ; 2-op & 3-op imul
            mov cx, -12
            imul cx, 11             ; -132
            imul dx, cx, -2         ; +264
            retf
        section .data
        res_lo: dw 0
        res_hi: dw 0
        """
        vm = X86SegVM(asm)
        vm.run()
        assert (vm.regs['si'] & 0xFF) == (-6 & 0xFF)
        assert ((vm.regs['si'] >> 8) & 0xFF) == (-3 & 0xFF)
        assert vm.regs['di'] == (-100 & 0xFFFF)
        assert vm.regs['bp'] == (-3 & 0xFFFF)
        u32 = (vm.read16(0, vm.data_addrs['res_hi']) << 16) | vm.read16(0, vm.data_addrs['res_lo'])
        assert u32 == 240000
        assert vm.regs['cx'] == (-132 & 0xFFFF)
        assert vm.regs['dx'] == 264

    def test_12_shifts_rotates_and_carry_flags(self):
        asm = """
        main:
            ; 32-bit left shift via shl + rcl: 0x0001_8003 << 1 = 0x0003_0006
            mov ax, 0x8003
            mov dx, 0x0001
            shl ax, 1
            rcl dx, 1

            ; arithmetic right shift sar preserves sign bit
            mov bx, 0xFF80          ; -128
            sar bx, 3               ; -16 (0xFFF0)

            ; rol and ror
            mov cx, 0x8001
            rol cx, 1               ; 0x0003
            mov si, 0x0003
            ror si, 1               ; 0x8001
            retf
        """
        vm = X86SegVM(asm)
        vm.run()
        assert vm.regs['ax'] == 0x0006
        assert vm.regs['dx'] == 0x0003
        assert vm.regs['bx'] == 0xFFF0
        assert vm.regs['cx'] == 0x0003
        assert vm.regs['si'] == 0x8001

    def test_13_lea_xchg_test_neg_not(self):
        asm = """
        main:
            mov bp, 0x2000
            mov bx, 0x0100
            mov si, 0x0024
            stc
            lea ax, [bp - 16]       ; 0x1FF0, must NOT clobber CF!
            mov dx, 0
            jnc .lost_cf
            mov dx, 1
        .lost_cf:
            lea cx, [bx + si + 8]   ; 0x012C
            xchg ax, cx
            mov di, 0x000F
            not di                  ; 0xFFF0
            mov si, 25
            neg si                  ; -25 (0xFFE7), CF=1
            test di, 0x000F         ; 0 -> ZF=1
            jne .bad_test
            inc dx
        .bad_test:
            retf
        """
        vm = X86SegVM(asm)
        vm.run()
        assert vm.regs['ax'] == 0x012C
        assert vm.regs['cx'] == 0x1FF0
        assert vm.regs['di'] == 0xFFF0
        assert vm.regs['si'] == (-25 & 0xFFFF)
        assert vm.regs['dx'] == 2

    def test_14_unsigned_and_signed_conditional_jumps_and_loop(self):
        asm = """
        main:
            xor bx, bx              ; bitmask of passed branch checks

            ; Unsigned: 0xFFFF > 0x0001 (ja / jae), 0x0001 < 0xFFFF (jb / jbe)
            mov ax, 0xFFFF
            cmp ax, 1
            ja .u1
            jmp .end
        .u1:
            or bx, 1
            mov ax, 1
            cmp ax, 0xFFFF
            jb .u2
            jmp .end
        .u2:
            or bx, 2
            cmp ax, 1
            jbe .u3
            jmp .end
        .u3:
            jae .u4
            jmp .end
        .u4:
            or bx, 4

            ; Signed: -1 (0xFFFF) < 1 (jl / jle), 5 > -5 (jg / jge)
            mov ax, -1
            cmp ax, 1
            jl .s1
            jmp .end
        .s1:
            jle .s2
            jmp .end
        .s2:
            or bx, 8
            mov ax, 5
            cmp ax, -5
            jg .s3
            jmp .end
        .s3:
            jge .s4
            jmp .end
        .s4:
            or bx, 16

            ; js / jns / je / jne / loop
            mov ax, -1
            or ax, ax
            js .s5
            jmp .end
        .s5:
            mov ax, 1
            or ax, ax
            jns .s6
            jmp .end
        .s6:
            or bx, 32
            mov cx, 5
            xor dx, dx
        .lp:
            add dx, cx
            loop .lp                ; 5+4+3+2+1 = 15
        .end:
            retf
        """
        vm = X86SegVM(asm)
        vm.run()
        assert vm.regs['bx'] == 0b111111
        assert vm.regs['dx'] == 15
        assert vm.regs['cx'] == 0

    def test_15_call_far_and_retf_cross_segment(self):
        caller_asm = """
        [ORG 0x0000]
        main:
            mov ax, 7
            mov bx, 6
            call far 0x2000:far_mul     ; AX = 42
            mov [res1], ax

            ; Indirect call far [far_vec]
            mov ax, 100
            call far [far_vec]          ; AX = 155
            mov [res2], ax
            retf

        section .data
        res1: dw 0
        res2: dw 0
        far_vec:
            dw 0                        ; patched to far_add55 offset
            dw 0x2000                   ; segment 0x2000
        """
        lib_asm = """
        [ORG 0x0000]
        far_mul:
            mul bx
            retf

        far_add55:
            add ax, 55
            retf
        """
        vm = X86SegVM(caller_asm, cs=0x1000, ds=0x1000, ss=0x4000, sp=0xFFFE)
        lib_syms = vm.load_module(lib_asm, seg=0x2000, org=0x0000)
        vm.write16(0x1000, vm.data_addrs['far_vec'], lib_syms['far_add55'])

        vm.run()
        assert vm.regs['cs'] == 0x1000
        assert vm.regs['sp'] == 0xFFFE
        assert vm.read16(0x1000, vm.data_addrs['res1']) == 42
        assert vm.read16(0x1000, vm.data_addrs['res2']) == 155

    def test_16_pushf_popf_pusha_popa(self):
        asm = """
        main:
            mov ax, 0x1111
            mov bx, 0x2222
            mov cx, 0x3333
            mov dx, 0x4444
            mov si, 0x5555
            mov di, 0x6666
            stc
            std
            pushf
            pusha

            ; Clobber all registers & flags
            xor ax, ax
            xor bx, bx
            xor cx, cx
            xor dx, dx
            xor si, si
            xor di, di
            clc
            cld

            popa
            popf
            retf
        """
        vm = X86SegVM(asm, ss=0x5000, sp=0xFF00)
        vm.run()
        assert vm.regs['ax'] == 0x1111
        assert vm.regs['bx'] == 0x2222
        assert vm.regs['cx'] == 0x3333
        assert vm.regs['dx'] == 0x4444
        assert vm.regs['si'] == 0x5555
        assert vm.regs['di'] == 0x6666
        assert vm.cf is True
        assert vm.df is True
        assert vm.regs['sp'] == 0xFF00

    def test_17_ivt_hardware_style_int_and_iret(self):
        isr_asm = """
        [ORG 0x0000]
        my_isr:
            push bp
            mov bp, sp
            ; [bp+0]=old_bp, [bp+2]=ret_ip, [bp+4]=caller_cs, [bp+6]=flags
            mov dx, [bp + 4]
            add ax, 0x1000
            pop bp
            iret
        """
        app_asm = """
        [ORG 0x0000]
        main:
            stc
            mov ax, 0x0234
            int 0x60
            ; Verify CF remained set after iret restored flags!
            mov bx, 0
            jnc .no_cf
            mov bx, 1
        .no_cf:
            retf
        """
        vm = X86SegVM(app_asm, cs=0x2500, ds=0x2500, ss=0x4000, sp=0xFFFE)
        isr_syms = vm.load_module(isr_asm, seg=0x1000, org=0x0000)
        # Install vector 0x60 in IVT at 0x0000:(0x60 * 4)
        vm.write16(0x0000, 0x60 * 4, isr_syms['my_isr'])
        vm.write16(0x0000, 0x60 * 4 + 2, 0x1000)

        vm.run()
        assert vm.regs['ax'] == 0x1234
        assert vm.regs['dx'] == 0x2500  # caller CS captured on stack!
        assert vm.regs['bx'] == 1
        assert vm.regs['cs'] == 0x2500

    def test_18_pluggable_register_int_handler(self):
        asm = """
        main:
            mov ax, 9
            mov bx, 8
            int 0x85
            retf
        """
        vm = X86SegVM(asm, cs=0x2000)
        seen = []

        def custom_85(v: X86SegVM, vec: int):
            seen.append(vec)
            v.regs['ax'] = (v.regs['ax'] * v.regs['bx']) & 0xFFFF

        vm.register_int_handler(0x85, custom_85)
        vm.run()
        assert seen == [0x85]
        assert vm.regs['ax'] == 72

    def test_19_protect_bda_memory_sanitizer(self):
        # 1. Direct write to 0x0000:0x0400 must fail
        vm1 = X86SegVM(
            "main:\n xor ax, ax\n mov es, ax\n mov byte [es:0x0400], 1\n retf",
            cs=0x2000,
            protect_bda=True,
        )
        with pytest.raises(RuntimeError, match="BDA memory violation"):
            vm1.run()

        # 2. Aliased segment write 0x0040:0x006C -> physical 0x0046C must also fail!
        vm2 = X86SegVM(
            "main:\n mov ax, 0x0040\n mov es, ax\n mov word [es:0x006C], 0x1234\n retf",
            cs=0x2000,
            protect_bda=True,
        )
        with pytest.raises(RuntimeError, match="BDA memory violation"):
            vm2.run()

        # 3. String instruction stosb into 0x0000:0x05FF must also fail!
        vm3 = X86SegVM(
            "main:\n xor ax, ax\n mov es, ax\n mov di, 0x05FF\n stosb\n retf",
            cs=0x2000,
            protect_bda=True,
        )
        with pytest.raises(RuntimeError, match="BDA memory violation"):
            vm3.run()

        # 4. Reading BDA and writing outside 0x00400..0x005FF (0x003FE and 0x00600) succeeds!
        vm4 = X86SegVM(
            """
            main:
                xor ax, ax
                mov es, ax
                mov al, [es:0x046C]         ; BDA read is allowed
                mov word [es:0x03FE], 0x11  ; 0x3FE..0x3FF is IVT, below BDA
                mov word [es:0x0600], 0x22  ; 0x600 is above BDA
                retf
            """,
            cs=0x2000,
            protect_bda=True,
        )
        vm4.run()
        assert vm4.read16(0x0000, 0x0600) == 0x22

        # 5. With protect_bda=False (default), BDA writes succeed
        vm5 = X86SegVM("main:\n mov byte [0x04F0], 7\n retf", protect_bda=False)
        vm5.run()
        assert vm5.mem[0x04F0] == 7


class TestLamaOSVMMocks:
    def test_20_mock_int80_ticks32_and_timers(self):
        asm = f"""
        main:
            mov ax, {SYS_TICKS}
            int 0x80
            mov [t_lo], ax
            mov [t_hi], dx

            mov ax, {SYS_TICKS32}
            mov bx, tick_dword
            int 0x80

            ; Configure timer slot 2 for 10 ticks
            mov ax, {SYS_TIMER}
            mov bx, 2
            mov cx, 10
            xor dx, dx
            int 0x80
            retf
        section .data
        t_lo: dw 0
        t_hi: dw 0
        tick_dword: dd 0
        """
        vm = X86SegVM(asm, cs=0x3001)
        mocks = LamaOSVMMocks(vm, ticks=0x12345678)
        vm.run()
        assert vm.read16(0x3001, vm.data_addrs['t_lo']) == 0x5678
        assert vm.read16(0x3001, vm.data_addrs['t_hi']) == 0x1234
        assert vm.read32(0x3001, vm.data_addrs['tick_dword']) == 0x12345678

        mocks.advance_ticks(12)
        assert mocks.ticks == 0x12345684

    def test_21_mock_int80_kheap_arena(self):
        asm = f"""
        main:
            mov ax, {SYS_KHEAP_ALLOC}
            mov bx, 128
            int 0x80
            mov [p1], ax

            mov ax, {SYS_KHEAP_ALLOC}
            mov bx, 256
            int 0x80
            mov [p2], ax

            mov ax, {SYS_KHEAP_USED}
            int 0x80
            mov [used_b], ax

            mov ax, {SYS_KHEAP_FREE}
            xor cx, cx
            int 0x80
            mov [free_b], ax
            retf
        section .data
        p1: dw 0
        p2: dw 0
        used_b: dw 0
        free_b: dw 0
        """
        vm = X86SegVM(asm, cs=0x3001)
        LamaOSVMMocks(vm)
        vm.run()
        assert vm.read16(0x3001, vm.data_addrs['p1']) == 0xA000
        assert vm.read16(0x3001, vm.data_addrs['p2']) == 0xA080
        assert vm.read16(0x3001, vm.data_addrs['used_b']) == 384
        assert vm.read16(0x3001, vm.data_addrs['free_b']) == 16384 - 384

    def test_22_mock_int80_hierarchical_vfs(self):
        asm = f"""
        main:
            ; mkdir /projects/lama
            mov ax, {SYS_VFS_MKDIR}
            mov bx, dir_path
            int 0x80

            ; chdir /projects/lama
            mov ax, {SYS_VFS_CHDIR}
            mov bx, dir_path
            int 0x80

            ; getcwd -> cwd_buf
            mov ax, {SYS_VFS_GETCWD}
            mov bx, cwd_buf
            mov cx, 64
            int 0x80

            ; write relative file "notes.txt"
            mov ax, {SYS_FS_WRITE}
            mov bx, rel_file
            mov cx, payload
            mov dx, 11
            int 0x80

            ; check exists & size via "../lama/notes.txt"
            mov ax, {SYS_FS_EXISTS}
            mov bx, dotdot_file
            xor cx, cx
            int 0x80
            mov [ex_res], ax

            mov ax, {SYS_FS_SIZE}
            mov bx, dotdot_file
            int 0x80
            mov [sz_res], ax

            ; rename notes.txt -> readme.txt
            mov ax, {SYS_FS_RENAME}
            mov bx, rel_file
            mov cx, renamed_file
            int 0x80

            ; read back from "/projects/lama/readme.txt"
            mov ax, {SYS_FS_READ}
            mov bx, abs_renamed
            mov cx, read_buf
            mov dx, 32
            int 0x80
            mov [rd_len], ax

            ; listdir count in current dir
            mov ax, {SYS_VFS_LISTDIR}
            xor bx, bx
            xor cx, cx
            int 0x80
            mov [ls_cnt], ax

            ; delete readme.txt & chdir / & rmdir /projects/lama
            mov ax, {SYS_FS_DELETE}
            mov bx, renamed_file
            int 0x80

            mov ax, {SYS_VFS_CHDIR}
            mov bx, root_dir
            int 0x80

            mov ax, {SYS_VFS_RMDIR}
            mov bx, dir_path
            int 0x80
            mov [rmdir_ok], ax
            retf

        section .data
        root_dir: db "/", 0
        dir_path: db "/projects/lama", 0
        rel_file: db "notes.txt", 0
        dotdot_file: db "../lama/notes.txt", 0
        renamed_file: db "readme.txt", 0
        abs_renamed: db "/projects/lama/readme.txt", 0
        payload: db "Hello VFS!!", 0
        ex_res: dw 0
        sz_res: dw 0
        rd_len: dw 0
        ls_cnt: dw 0
        rmdir_ok: dw 0

        section .bss
        _bss_start:
        cwd_buf: resb 64
        read_buf: resb 32
        _bss_end:
        """
        vm = X86SegVM(asm, cs=0x3001)
        LamaOSVMMocks(vm)
        vm.run()
        assert vm.read_cstr(0x3001, vm.data_addrs['cwd_buf']) == "/projects/lama"
        assert vm.read16(0x3001, vm.data_addrs['ex_res']) == 1
        assert vm.read16(0x3001, vm.data_addrs['sz_res']) == 11
        assert vm.read16(0x3001, vm.data_addrs['rd_len']) == 11
        assert vm.read_cstr(0x3001, vm.data_addrs['read_buf']) == "Hello VFS!!"
        assert vm.read16(0x3001, vm.data_addrs['ls_cnt']) == 1
        assert vm.read16(0x3001, vm.data_addrs['rmdir_ok']) == 1

    def test_23_mock_int80_mcb_paragraph_allocator_arena(self):
        asm = f"""
        main:
            ; Allocate 0x0100 paragraphs (4 KB) -> should get 0x3001
            mov ax, {SYS_MCB_ALLOC}
            mov bx, 0x0100
            xor cx, cx
            int 0x80
            mov [seg1], ax

            ; Allocate 0x0200 paragraphs (8 KB) -> should get 0x3102
            mov ax, {SYS_MCB_ALLOC}
            mov bx, 0x0200
            xor cx, cx
            int 0x80
            mov [seg2], ax

            ; Free seg1 and seg2 -> should coalesce back to full 0x4FFF free paragraphs!
            mov ax, {SYS_MCB_FREE}
            mov bx, [seg1]
            int 0x80

            mov ax, {SYS_MCB_FREE}
            mov bx, [seg2]
            int 0x80

            ; Query MCB free stats
            mov ax, {SYS_MCB_STAT}
            xor dx, dx
            int 0x80
            mov [tot_free], ax
            mov [max_free], bx

            ; Attempt oversize alloc (0x6000 > 0x4FFF) -> AX=0, CF=1
            mov ax, {SYS_MCB_ALLOC}
            mov bx, 0x6000
            xor cx, cx
            int 0x80
            mov [oom_ax], ax
            mov word [oom_cf], 0
            jnc .no_oom
            mov word [oom_cf], 1
        .no_oom:
            retf

        section .data
        seg1: dw 0
        seg2: dw 0
        tot_free: dw 0
        max_free: dw 0
        oom_ax: dw 1
        oom_cf: dw 0
        """
        vm = X86SegVM(asm, cs=0x2000)
        mocks = LamaOSVMMocks(vm)
        vm.run()
        assert vm.read16(0x2000, vm.data_addrs['seg1']) == 0x3001
        assert vm.read16(0x2000, vm.data_addrs['seg2']) == 0x3102
        # Verify real MCB 'Z' signature at physical 0x3000:0 after coalescing
        assert vm.read8(0x3000, 0) == ord('Z')
        assert vm.read16(0x2000, vm.data_addrs['tot_free']) == 0x4FFF
        assert vm.read16(0x2000, vm.data_addrs['max_free']) == 0x4FFF
        assert vm.read16(0x2000, vm.data_addrs['oom_ax']) == 0
        assert vm.read16(0x2000, vm.data_addrs['oom_cf']) == 1

        # Also test Python-side MCB in-place shrink & grow
        s = mocks.mcb_alloc(0x80)
        assert 0x3001 <= s <= 0x7FFF
        assert mocks.mcb_resize(s, 0x40) is True
        assert mocks.mcb_resize(s, 0x100) is True
        assert mocks.mcb_free(s) is True

    def test_24_mock_int80_unified_cli_args(self):
        asm = f"""
        main:
            mov ax, {SYS_SET_CMDLINE}
            mov bx, cmd_str
            int 0x80

            mov ax, {SYS_GET_CMDLINE}
            mov bx, raw_out
            mov cx, 64
            int 0x80

            ; argc
            mov ax, {SYS_CLI_ARGS}
            xor dx, dx
            int 0x80
            mov [argc_val], ax

            ; argv[2] -> "hello world"
            mov ax, {SYS_CLI_ARGS}
            mov bx, 2
            mov cx, arg2_out
            mov dx, 1
            int 0x80
            retf

        section .data
        cmd_str: db 'grep -i "hello world" notes.txt', 0
        argc_val: dw 0

        section .bss
        raw_out: resb 64
        arg2_out: resb 64
        """
        vm = X86SegVM(asm, cs=0x3001)
        LamaOSVMMocks(vm)
        vm.run()
        assert vm.read16(0x3001, vm.data_addrs['argc_val']) == 4
        assert vm.read_cstr(0x3001, vm.data_addrs['arg2_out']) == "hello world"
        assert "grep -i" in vm.read_cstr(0x3001, vm.data_addrs['raw_out'])

    def test_25_mock_int80_16_slot_environment(self):
        asm = f"""
        main:
            ; Read default USER -> "root"
            mov ax, {SYS_ENV}
            mov bx, k_user
            mov cx, val_buf
            xor dx, dx
            int 0x80

            ; Set custom EDITOR=vim
            mov ax, {SYS_ENV}
            mov bx, k_editor
            mov cx, v_vim
            mov dx, 1
            int 0x80

            ; Read back EDITOR
            mov ax, {SYS_ENV}
            mov bx, k_editor
            mov cx, ed_buf
            xor dx, dx
            int 0x80

            ; Count active slots (4 defaults + 1 = 5)
            mov ax, {SYS_ENV}
            mov dx, 4
            int 0x80
            mov [cnt_after], ax
            retf

        section .data
        k_user: db "USER", 0
        k_editor: db "EDITOR", 0
        v_vim: db "vim", 0
        cnt_after: dw 0

        section .bss
        val_buf: resb 32
        ed_buf: resb 32
        """
        vm = X86SegVM(asm, cs=0x3001)
        mocks = LamaOSVMMocks(vm)
        vm.run()
        assert vm.read_cstr(0x3001, vm.data_addrs['val_buf']) == "root"
        assert vm.read_cstr(0x3001, vm.data_addrs['ed_buf']) == "vim"
        assert vm.read16(0x3001, vm.data_addrs['cnt_after']) == 5

        # Fill remaining 11 slots up to full 16-slot capacity
        for idx in range(11):
            assert mocks.env_set(f"VAR_{idx}", f"VAL_{idx}") is True
        assert mocks.env_count() == 16
        # 17th new key must fail when all 16 slots are occupied
        assert mocks.env_set("OVERFLOW_KEY", "1") is False
        # Unsetting frees a slot so a new key succeeds
        assert mocks.env_unset("VAR_0") is True
        assert mocks.env_set("NEW_KEY", "ok") is True
        assert mocks.env_get("NEW_KEY") == "ok"

    def test_26_mock_int80_ipc_fifo_queues(self):
        asm = f"""
        main:
            ; Send 3 messages into IPC channel 2
            mov ax, {SYS_IPC}
            mov bx, 2
            mov cx, m1
            xor dx, dx
            int 0x80

            mov ax, {SYS_IPC}
            mov bx, 2
            mov cx, m2
            xor dx, dx
            int 0x80

            mov ax, {SYS_IPC}
            mov bx, 2
            mov cx, m3
            xor dx, dx
            int 0x80

            ; Check queue depth == 3
            mov ax, {SYS_IPC}
            mov bx, 2
            mov dx, 2
            int 0x80
            mov [q_depth], ax

            ; Recv first two in FIFO order
            mov ax, {SYS_IPC}
            mov bx, 2
            mov cx, out1
            mov dx, 1
            int 0x80

            mov ax, {SYS_IPC}
            mov bx, 2
            mov cx, out2
            mov dx, 1
            int 0x80

            ; Clear remaining
            mov ax, {SYS_IPC}
            mov bx, 2
            mov dx, 3
            int 0x80
            retf

        section .data
        m1: db "first_msg", 0
        m2: db "second_msg", 0
        m3: db "third_msg", 0
        q_depth: dw 0

        section .bss
        out1: resb 32
        out2: resb 32
        """
        vm = X86SegVM(asm, cs=0x3001)
        mocks = LamaOSVMMocks(vm)
        vm.run()
        assert vm.read16(0x3001, vm.data_addrs['q_depth']) == 3
        assert vm.read_cstr(0x3001, vm.data_addrs['out1']) == "first_msg"
        assert vm.read_cstr(0x3001, vm.data_addrs['out2']) == "second_msg"
        assert len(mocks.ipc_queues[2]) == 0

    def test_27_mock_int81_sysui_events_and_draw_log(self):
        asm = f"""
        main:
            mov ax, {SYSUI_INIT}
            mov bx, 320
            mov cx, 200
            mov dx, 0x13
            int 0x81

            mov ax, {SYSUI_CLEAR}
            mov bx, 1
            int 0x81

            mov ax, {SYSUI_DRAW_WINDOW}
            mov bx, 10
            mov cx, 15
            mov dx, win_title
            mov si, 200
            mov di, 120
            int 0x81

            mov ax, {SYSUI_DRAW_RECT}
            mov bx, 20
            mov cx, 40
            mov dx, 80
            mov si, 30
            mov di, 7
            int 0x81

            mov ax, {SYSUI_DRAW_TEXT}
            mov bx, 24
            mov cx, 48
            mov dx, lbl_txt
            mov si, 15
            int 0x81

            mov ax, {SYSUI_DRAW_BUTTON}
            mov bx, 60
            mov cx, 90
            mov dx, btn_txt
            mov si, 50
            mov di, 16
            int 0x81

            mov ax, {SYSUI_EVENT_COUNT}
            int 0x81
            mov [ev_cnt], ax

            ; Poll key event into evt1_struct
            mov ax, {SYSUI_POLL_EVENT}
            mov bx, evt1_struct
            int 0x81

            ; Poll mouse event via registers
            mov ax, {SYSUI_POLL_EVENT}
            xor bx, bx
            int 0x81
            mov [m_type], ax
            mov [m_x], bx
            mov [m_y], cx

            ; Poll empty queue -> UI_EVT_NONE
            mov ax, {SYSUI_POLL_EVENT}
            xor bx, bx
            int 0x81
            mov [empty_type], ax

            mov ax, {SYSUI_FLIP}
            int 0x81
            mov [frame_no], ax
            retf

        section .data
        win_title: db "Control Panel", 0
        lbl_txt: db "Status: Ready", 0
        btn_txt: db "Apply", 0
        ev_cnt: dw 0
        m_type: dw 0
        m_x: dw 0
        m_y: dw 0
        empty_type: dw 99
        frame_no: dw 0

        section .bss
        evt1_struct: resw 4
        """
        vm = X86SegVM(asm, cs=0x3001)
        mocks = LamaOSVMMocks(vm)
        mocks.inject_key(0x1C0D)
        mocks.inject_mouse(75, 98, buttons=1, evt_type=UI_EVT_MOUSE_DOWN)
        vm.run()

        assert vm.read16(0x3001, vm.data_addrs['ev_cnt']) == 2
        assert vm.read16(0x3001, vm.data_addrs['evt1_struct']) == UI_EVT_KEY
        assert vm.read16(0x3001, vm.data_addrs['evt1_struct'] + 2) == 0x1C0D
        assert vm.read16(0x3001, vm.data_addrs['m_type']) == UI_EVT_MOUSE_DOWN
        assert vm.read16(0x3001, vm.data_addrs['m_x']) == 75
        assert vm.read16(0x3001, vm.data_addrs['m_y']) == 98
        assert vm.read16(0x3001, vm.data_addrs['empty_type']) == UI_EVT_NONE
        assert vm.read16(0x3001, vm.data_addrs['frame_no']) == 1

        ops = [entry["op"] for entry in mocks.draw_log]
        assert ops == ["init", "clear", "window", "rect", "text", "button", "flip"]
        assert mocks.draw_log[2]["title"] == "Control Panel"
        assert mocks.draw_log[4]["text"] == "Status: Ready"

    def test_28_mock_int82_sysnet_ping_dns_http(self):
        asm = f"""
        main:
            mov ax, {SYSNET_STATUS}
            int 0x82
            mov [link_up], ax

            ; DNS resolve "api.lama" -> 192.168.50.9
            mov ax, {SYSNET_DNS}
            mov bx, host_api
            mov cx, ip_out
            int 0x82

            ; Ping "api.lama"
            mov ax, {SYSNET_PING}
            mov bx, host_api
            int 0x82
            mov [ping_ms], ax

            ; Ping unknown host -> 0xFFFF & CF=1
            mov ax, {SYSNET_PING}
            mov bx, host_dead
            int 0x82
            mov [dead_ping], ax

            ; HTTP GET custom endpoint
            mov ax, {SYSNET_HTTP_GET}
            mov bx, url_json
            mov cx, http_buf
            mov dx, 64
            int 0x82
            mov [get_status], ax
            mov [get_len], cx

            ; HTTP GET missing endpoint -> 404
            mov ax, {SYSNET_HTTP_GET}
            mov bx, url_404
            mov cx, missing_buf
            mov dx, 32
            int 0x82
            mov [miss_status], ax

            ; HTTP POST
            mov ax, {SYSNET_HTTP_POST}
            mov bx, url_post
            mov si, post_payload
            mov di, 7
            mov cx, post_resp
            mov dx, 32
            int 0x82
            mov [post_status], ax
            retf

        section .data
        host_api: db "api.lama", 0
        host_dead: db "unreachable.invalid", 0
        url_json: db "http://api.lama/v1/health", 0
        url_404: db "http://api.lama/v1/nope", 0
        url_post: db "http://api.lama/v1/echo", 0
        post_payload: db "ping=42", 0
        link_up: dw 0
        ping_ms: dw 0
        dead_ping: dw 0
        get_status: dw 0
        get_len: dw 0
        miss_status: dw 0
        post_status: dw 0

        section .bss
        ip_out: resb 4
        http_buf: resb 64
        missing_buf: resb 32
        post_resp: resb 32
        """
        vm = X86SegVM(asm, cs=0x3001)
        mocks = LamaOSVMMocks(vm)
        mocks.register_dns("api.lama", "192.168.50.9")
        mocks.register_ping("api.lama", 19)
        mocks.register_http("http://api.lama/v1/health", status=200, body='{"ok":true}')
        mocks.register_http("http://api.lama/v1/echo", status=201, body="CREATED", method="POST")

        vm.run()
        assert vm.read16(0x3001, vm.data_addrs['link_up']) == 1
        assert list(vm.read_bytes(0x3001, vm.data_addrs['ip_out'], 4)) == [192, 168, 50, 9]
        assert vm.read16(0x3001, vm.data_addrs['ping_ms']) == 19
        assert vm.read16(0x3001, vm.data_addrs['dead_ping']) == 0xFFFF
        assert vm.read16(0x3001, vm.data_addrs['get_status']) == 200
        assert vm.read16(0x3001, vm.data_addrs['get_len']) == 11
        assert vm.read_cstr(0x3001, vm.data_addrs['http_buf']) == '{"ok":true}'
        assert vm.read16(0x3001, vm.data_addrs['miss_status']) == 404
        assert vm.read16(0x3001, vm.data_addrs['post_status']) == 201
        assert vm.read_cstr(0x3001, vm.data_addrs['post_resp']) == "CREATED"
        assert mocks.net_log[-1]["req_body"] == b"ping=42"
