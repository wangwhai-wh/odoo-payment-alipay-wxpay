# -*- coding: utf-8 -*-
{
    "name": "Payment Provider: Alipay & WeChat Pay",
    "version": "20.0.1.3.0",
    "category": "Accounting/Payment Providers",
    "sequence": 350,
    "summary": "Alipay & WeChat Pay unified provider (API + exact-amount QR + static QR)",
    "description": """
Alipay & WeChat Pay for Odoo 20
===============================
- Alipay: PC page pay (alipay.trade.page.pay), exact-amount QR (alipay.trade.precreate)
- WeChat Pay: API v3 Native exact-amount QR, AES-256-GCM callback decryption
- Static collection QR for both, with manual reconciliation
- Refunds (full & partial) through the provider API
""",
    "author": "Custom",
    "license": "LGPL-3",
    "depends": ["payment", "website"],
    "external_dependencies": {
        "python": ["cryptography", "requests"],
    },
    "data": [
        "views/payment_provider_views.xml",
        "views/payment_templates.xml",
        "data/payment_provider_data.xml",
        "data/payment_method_data.xml",
    ],
    "post_init_hook": "post_init_hook",
    "uninstall_hook": "uninstall_hook",
    "installable": True,
    "application": False,
}
