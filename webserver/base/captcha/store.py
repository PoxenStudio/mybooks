#!/usr/bin/env python3
# -*- coding: UTF-8 -*-

from webserver.base.bounded_store import BoundedTTLStore

CAPTCHA_TTL_SECONDS = 180
TICKET_TTL_SECONDS = 600

challenge_store = BoundedTTLStore(max_size=5000, ttl_seconds=CAPTCHA_TTL_SECONDS)
ticket_store = BoundedTTLStore(max_size=5000, ttl_seconds=TICKET_TTL_SECONDS)
