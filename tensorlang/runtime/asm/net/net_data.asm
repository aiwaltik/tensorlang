; --- NETWORK DATA SECTION ---
net_initialized:     db 0
net_mac:             db 0x52, 0x54, 0x00, 0x12, 0x34, 0x56
net_ip:              db 10, 0, 2, 15
net_gateway_ip:      db 10, 0, 2, 2
net_dns_ip:          db 10, 0, 2, 3
net_gateway_mac:     db 0x52, 0x55, 0x0A, 0x00, 0x02, 0x02
net_target_ip:       db 0, 0, 0, 0
net_next_pkt:        db 0x46
net_seq_num:         dw 1
net_time_start:      dw 0
net_ip_str_buf:      times 32 db 0
net_mac_str_buf:     times 32 db 0
net_domain_buf:      times 64 db 0
net_dns_tx_id:       dw 0x1234
net_packet_buf:      times 1536 db 0
net_recv_buf:        times 1536 db 0
