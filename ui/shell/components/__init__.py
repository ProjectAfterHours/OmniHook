"""Reusable pieces shared by the full window and the compact window.

Each consumes AppState through ShellContext and sends intent through
ctx.command / ctx.dial — none holds call or device state of its own.
"""
