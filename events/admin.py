from django.contrib import admin
from .models import Event, Guest, GuestRole, SatisfactionQuestion, SatisfactionResponse


@admin.register(Event)
class EventAdmin(admin.ModelAdmin):
    list_display = ('name', 'date_label', 'location_name', 'pass_price', 'is_active', 'is_archived', 'created_at')
    list_filter = ('is_active', 'is_archived')
    search_fields = ('name', 'location_name', 'location_address')


@admin.register(GuestRole)
class GuestRoleAdmin(admin.ModelAdmin):
    search_fields = ('name',)


@admin.register(Guest)
class GuestAdmin(admin.ModelAdmin):
    list_display = ('name', 'event', 'guest_type', 'parent', 'role', 'school', 'gender', 'amount_paid', 'raffle_number', 'is_checked_in', 'created_at')
    list_filter = ('event', 'guest_type', 'role', 'school', 'gender', 'is_checked_in')
    search_fields = ('name', 'email', 'phone', 'school', 'raffle_number')


@admin.register(SatisfactionQuestion)
class SatisfactionQuestionAdmin(admin.ModelAdmin):
    list_display = ('text', 'question_type', 'is_active', 'order')
    list_editable = ('question_type', 'is_active', 'order')
    search_fields = ('text',)


@admin.register(SatisfactionResponse)
class SatisfactionResponseAdmin(admin.ModelAdmin):
    list_display = ('guest', 'question', 'rating', 'answer_text', 'created_at')
    list_filter = ('question', 'rating')
    search_fields = ('guest__name', 'answer_text')
