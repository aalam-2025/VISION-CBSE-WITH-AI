from django.contrib import admin
from django.contrib.auth.admin import UserAdmin
from .models import User, SiteConfiguration, Question, QuestionImport, Exam, ExamQuestion, ExamGrant, ExamAttempt, ExamAnswer, Announcement, Notification, RecheckRequest, RecheckItem, TechnicalError, ProgrammingAssignment, ProgrammingQuestion, ProgrammingSubmission, ProgrammingAnswer, ProgrammingReview, ProgrammingAnswerReview, ProgrammingLineAnnotation

@admin.register(User)
class PortalUserAdmin(UserAdmin):
    fieldsets = UserAdmin.fieldsets + (("VISION CBSE WITH AI", {"fields": ("display_name", "role", "profile_picture", "accent_color", "theme_mode")}),)
    list_display = ("username", "display_name", "role", "is_active")
    list_filter = ("role", "is_active")

admin.site.register([SiteConfiguration, Question, QuestionImport, Exam, ExamQuestion, ExamGrant, ExamAttempt, ExamAnswer, Announcement, Notification, RecheckRequest, RecheckItem, TechnicalError, ProgrammingAssignment, ProgrammingQuestion, ProgrammingSubmission, ProgrammingAnswer, ProgrammingReview, ProgrammingAnswerReview, ProgrammingLineAnnotation])
