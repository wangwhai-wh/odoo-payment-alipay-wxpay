# -*- coding: utf-8 -*-
from . import controllers
from . import models
from . import utils

from odoo.addons.payment import reset_payment_provider, setup_provider


def post_init_hook(env):
    """安装后初始化：激活默认付款方式、按公司复制 provider、开启后处理 cron。"""
    setup_provider(env, "alipay")
    setup_provider(env, "wxpay")


def uninstall_hook(env):
    reset_payment_provider(env, "alipay")
    reset_payment_provider(env, "wxpay")
