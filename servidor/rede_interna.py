"""Só rede interna: o servidor e o painel nunca atendem a internet.

São três barreiras, uma por cima da outra:
1. o firewall (ufw) só abre a porta para a rede local (instalador);
2. o PC da operadora fica atrás do roteador da escola, sem redirecionamento;
3. aqui, o próprio programa recusa qualquer pedido que venha de um endereço
   que não seja de rede interna (10.x, 172.16–31.x, 192.168.x, a própria
   máquina), mesmo que as duas primeiras falhem.
"""

import ipaddress
import socket


def e_endereco_interno(endereco: str | None) -> bool:
    try:
        ip = ipaddress.ip_address((endereco or "").split("%")[0])
    except ValueError:
        return False
    if ip.version == 6 and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip.is_private or ip.is_loopback or ip.is_link_local


def e_rede_interna(rede: str) -> bool:
    """A faixa inteira (ex.: 192.168.1.0/24) é de rede interna?"""
    try:
        faixa = ipaddress.ip_network(rede, strict=False)
    except ValueError:
        return False
    return faixa.is_private and not faixa.is_loopback


def endereco_nesta_rede() -> str | None:
    """O IP desta máquina na rede local (o que os notebooks devem usar).

    Truque do UDP: "conectar" um socket UDP não manda pacote nenhum, só faz o
    sistema escolher a interface de saída, e daí sai o IP local.
    """
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("10.255.255.255", 1))
        endereco = sock.getsockname()[0]
    except OSError:
        return None
    finally:
        sock.close()
    return endereco if e_endereco_interno(endereco) and not endereco.startswith("127.") else None
