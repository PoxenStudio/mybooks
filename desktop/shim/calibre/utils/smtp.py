# -*- coding: utf-8 -*-
"""calibre.utils.smtp：sendmail（签名对齐真 calibre，供 mybooks services/mail.py）。

真值调用形状（mybooks services/mail.py:189）：
  sendmail(mail_string, from_=..., to=..., timeout=..., port=...,
           encryption=..., relay=..., username=..., password=...)
"""
import smtplib


def sendmail(mail, from_, to, timeout=60, port=None, encryption="TLS",
             relay=None, username=None, password=None, *args, **kwargs):
    """发送已序列化的邮件字符串。encryption: TLS / SSL / None。"""
    if isinstance(to, str):
        to = [to]
    host = relay or ""
    if not host:
        raise ValueError("sendmail: 缺少 relay（SMTP 服务器地址）")
    if encryption == "SSL":
        server = smtplib.SMTP_SSL(host, int(port or 465), timeout=timeout)
    else:
        server = smtplib.SMTP(host, int(port or 25), timeout=timeout)
        if encryption == "TLS":
            server.starttls()
    try:
        if username:
            server.login(username, password or "")
        server.sendmail(from_, to, mail)
    finally:
        try:
            server.quit()
        except Exception:
            pass
    return []
