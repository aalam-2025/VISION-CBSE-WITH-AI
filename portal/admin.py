from django.contrib import admin
from django.contrib.auth.admin import UserAdmin
from .models import User, SiteConfiguration, Question, QuestionImport, Exam, ExamQuestion, ExamGrant, ExamAttempt, ExamAnswer, Announcement, Notification, RecheckRequest, RecheckItem, TechnicalError, ProgrammingAssignment, ProgrammingQuestion, ProgrammingSubmission, ProgrammingAnswer, ProgrammingReview, ProgrammingAnswerReview, ProgrammingLineAnnotation, Conversation, ConversationMember, ChatMessage, ChatDelivery, ChatReaction, ChatTyping

@admin.register(User)
class PortalUserAdmin(UserAdmin):
    fieldsets = UserAdmin.fieldsets + (("VISION CBSE WITH AI", {"fields": ("display_name", "role", "profile_picture", "accent_color", "theme_mode", "last_seen_at")}),)
    list_display = ("username", "display_name", "role", "is_active", "last_seen_at")
    list_filter = ("role", "is_active")

admin.site.register([SiteConfiguration, Question, QuestionImport, Exam, ExamQuestion, ExamGrant, ExamAttempt, ExamAnswer, Announcement, Notification, RecheckRequest, RecheckItem, TechnicalError, ProgrammingAssignment, ProgrammingQuestion, ProgrammingSubmission, ProgrammingAnswer, ProgrammingReview, ProgrammingAnswerReview, ProgrammingLineAnnotation, Conversation, ConversationMember, ChatMessage, ChatDelivery, ChatReaction, ChatTyping])
