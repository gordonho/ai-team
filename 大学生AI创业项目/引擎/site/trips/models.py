# -*- coding: utf-8 -*-
"""单据归属：留存目录是按文件存的，这里只记「哪一批属于谁」。

不复制报告内容——报告的唯一真相仍是 留存/日/批/报告.json，
模型只存指针 + 冗余的结论计数，方便列表页不解析磁盘就能排序。
"""
from django.conf import settings
from django.db import models


class 单据记录(models.Model):
    归属 = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                             related_name="单据", verbose_name="归属用户")
    日 = models.CharField("留存日期目录", max_length=32)
    批 = models.CharField("留存批次目录", max_length=255)
    文件名 = models.CharField("原始文件名", max_length=255)
    模式 = models.CharField("解析模式", max_length=16, default="")
    可报 = models.PositiveIntegerField(default=0)
    存疑 = models.PositiveIntegerField(default=0)
    不可报 = models.PositiveIntegerField(default=0)
    缺口 = models.PositiveIntegerField(default=0)
    创建 = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "单据记录"
        verbose_name_plural = "单据记录"
        ordering = ["-创建"]
        indexes = [models.Index(fields=["归属", "-创建"])]
        constraints = [
            models.UniqueConstraint(fields=["归属", "日", "批"], name="同一用户同一批次唯一"),
        ]

    def __str__(self):
        return f"{self.归属_id} {self.日}/{self.批}"

    @property
    def 总数(self):
        return self.可报 + self.存疑 + self.不可报
