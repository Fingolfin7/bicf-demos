from django import template

from events.inbox import allowed

register = template.Library()
register.simple_tag(allowed, name="can_send_test")
