import json
from django import forms
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.conf import settings
from .models import User, Question, Exam, ExamQuestion, Announcement, SiteConfiguration, RecheckRequest
from .storage_utils import upload_is_allowed

ALLOWED_EXTENSIONS = {"pdf", "docx", "xlsx", "xls", "csv"}
ALLOWED_IMAGE_EXTENSIONS = {"jpg", "jpeg", "png", "webp"}
ALLOWED_AUDIO_EXTENSIONS = {"mp3", "wav", "ogg", "m4a"}

def _validate_uploaded_extension(upload, allowed, label):
    extension = upload.name.rsplit(".", 1)[-1].lower() if "." in upload.name else ""
    if extension not in allowed:
        raise ValidationError(f"Unsupported {label} format. Allowed: {', '.join(sorted(allowed))}.")

class SharedPasswordForm(forms.Form):
    password = forms.CharField(widget=forms.PasswordInput(attrs={"autocomplete": "current-password"}), label="Shared website password")

class ProfilePasswordForm(forms.Form):
    password = forms.CharField(widget=forms.PasswordInput(attrs={"autocomplete": "current-password"}), label="Individual portal password")

class UserCreateForm(forms.ModelForm):
    password = forms.CharField(widget=forms.PasswordInput, min_length=8)
    role = forms.ChoiceField(choices=[("STUDENT", "Student"), ("ADMIN", "Creator/Admin")])
    class Meta:
        model = User
        fields = ["display_name", "role", "password", "profile_picture"]
    def clean_profile_picture(self):
        picture = self.cleaned_data.get("profile_picture")
        if picture:
            _validate_uploaded_extension(picture, ALLOWED_IMAGE_EXTENSIONS, "image")
            if picture.size > settings.MAX_UPLOAD_BYTES: raise ValidationError("Maximum upload size is 25 MB.")
            allowed, warning = upload_is_allowed(picture.size)
            if not allowed: raise ValidationError(warning)
        return picture
    def clean_password(self):
        pw = self.cleaned_data["password"]
        cfg = SiteConfiguration.current()
        if len(pw) < 8: raise ValidationError("Password must be at least 8 characters.")
        if cfg.require_uppercase and not any(c.isupper() for c in pw): raise ValidationError("Include an uppercase letter.")
        if cfg.require_lowercase and not any(c.islower() for c in pw): raise ValidationError("Include a lowercase letter.")
        if cfg.require_number and not any(c.isdigit() for c in pw): raise ValidationError("Include a number.")
        if cfg.require_special and not any(not c.isalnum() for c in pw): raise ValidationError("Include a special character.")
        return pw

class QuestionForm(forms.ModelForm):
    options_json = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 5, "placeholder": '[{"key":"A","text":"Option A"}]'}), label="Options (JSON)")
    correct_answer_json = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 3, "placeholder": '{"value":"A"} or {"values":["A","B"]}'}), label="Correct answer (JSON)")
    class Meta:
        model = Question
        fields = ["subject", "class_name", "chapter", "topic", "question_type", "text", "passage", "image", "marks", "negative_marks", "positive_per_correct_option", "deduction_per_wrong_option", "evaluation_mode", "numerical_tolerance", "options_json", "correct_answer_json"]
        widgets = {"text": forms.Textarea(attrs={"rows": 4}), "passage": forms.Textarea(attrs={"rows": 3})}
    def __init__(self, *args, **kwargs):
        instance = kwargs.get("instance")
        super().__init__(*args, **kwargs)
        if instance and instance.pk:
            self.fields["options_json"].initial = json.dumps(instance.options, ensure_ascii=False, indent=2)
            self.fields["correct_answer_json"].initial = json.dumps(instance.correct_answer, ensure_ascii=False, indent=2)
    def clean_image(self):
        image = self.cleaned_data.get("image")
        if image:
            _validate_uploaded_extension(image, ALLOWED_IMAGE_EXTENSIONS, "image")
            if image.size > settings.MAX_UPLOAD_BYTES: raise ValidationError("Maximum upload size is 25 MB.")
            allowed, warning = upload_is_allowed(image.size)
            if not allowed: raise ValidationError(warning)
        return image
    def clean(self):
        cleaned = super().clean()
        for src, target in [("options_json", "options"), ("correct_answer_json", "correct_answer")]:
            raw = cleaned.get(src, "").strip()
            try: cleaned[target] = json.loads(raw) if raw else ([] if target == "options" else {})
            except json.JSONDecodeError: self.add_error(src, "Enter valid JSON.")
        return cleaned
    def save(self, commit=True):
        obj = super().save(commit=False)
        obj.options = self.cleaned_data.get("options", [])
        obj.correct_answer = self.cleaned_data.get("correct_answer", {})
        if commit: obj.save()
        return obj

class ExamForm(forms.ModelForm):
    assigned_students = forms.ModelMultipleChoiceField(queryset=User.objects.filter(role="STUDENT", is_active=True), required=False, widget=forms.CheckboxSelectMultiple, label="Assigned students")
    grade_ranges_json = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 4, "placeholder": '{"A1":{"min":91,"max":100},"A2":{"min":81,"max":90}}'}), label="Grade ranges (JSON, optional)")
    class Meta:
        model = Exam
        fields = ["title", "subject", "class_name", "description", "instructions", "duration_minutes", "start_at", "availability_mode", "shuffle_questions", "shuffle_options", "passing_percentage", "assigned_students", "grade_ranges_json"]
        widgets = {"description": forms.Textarea(attrs={"rows": 2}), "instructions": forms.Textarea(attrs={"rows": 4}), "start_at": forms.DateTimeInput(attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M")}
        labels = {"duration_minutes": "Individual duration (minutes)", "start_at": "Start date and time (Asia/Kolkata)"}
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["start_at"].input_formats = ["%Y-%m-%dT%H:%M"]
        if self.instance and self.instance.pk:
            self.fields["grade_ranges_json"].initial = json.dumps(self.instance.grade_ranges or {}, ensure_ascii=False, indent=2)
    def clean_grade_ranges_json(self):
        raw = self.cleaned_data.get("grade_ranges_json", "").strip()
        if not raw: return {}
        try: data = json.loads(raw)
        except json.JSONDecodeError: raise ValidationError("Grade ranges must be valid JSON.")
        if not isinstance(data, dict): raise ValidationError("Grade ranges must be a JSON object.")
        for label, bounds in data.items():
            if not isinstance(bounds, dict) or "min" not in bounds or "max" not in bounds:
                raise ValidationError(f"Grade '{label}' must contain min and max values.")
            try: low, high = float(bounds["min"]), float(bounds["max"])
            except (TypeError, ValueError): raise ValidationError(f"Grade '{label}' bounds must be numbers.")
            if low < 0 or high > 100 or low > high:
                raise ValidationError(f"Grade '{label}' must satisfy 0 <= min <= max <= 100.")
        return data
    def save(self, commit=True):
        obj = super().save(commit=False)
        obj.grade_ranges = self.cleaned_data.get("grade_ranges_json", {})
        if commit: obj.save(); self.save_m2m()
        return obj

class AddExamQuestionForm(forms.ModelForm):
    class Meta:
        model = ExamQuestion
        fields = ["section", "question_type", "text", "passage", "options", "correct_answer", "marks", "negative_marks", "positive_per_correct_option", "deduction_per_wrong_option", "evaluation_mode", "numerical_tolerance", "case_group"]
        widgets = {"text": forms.Textarea(attrs={"rows": 3}), "passage": forms.Textarea(attrs={"rows": 3}), "options": forms.Textarea(attrs={"rows": 4}), "correct_answer": forms.Textarea(attrs={"rows": 3})}
    def clean_options(self):
        v = self.cleaned_data["options"]
        if isinstance(v, str):
            try: return json.loads(v)
            except json.JSONDecodeError: raise ValidationError("Options must be valid JSON.")
        return v
    def clean_correct_answer(self):
        v = self.cleaned_data["correct_answer"]
        if isinstance(v, str):
            try: return json.loads(v)
            except json.JSONDecodeError: raise ValidationError("Correct answer must be valid JSON.")
        return v

class AnnouncementForm(forms.ModelForm):
    recipients = forms.ModelMultipleChoiceField(queryset=User.objects.filter(is_active=True), required=False, widget=forms.CheckboxSelectMultiple)
    class Meta:
        model = Announcement
        fields = ["title", "body", "audience", "recipients"]
        widgets = {"body": forms.Textarea(attrs={"rows": 5})}

class ImportUploadForm(forms.Form):
    file = forms.FileField()
    def clean_file(self):
        f = self.cleaned_data["file"]
        ext = f.name.rsplit(".", 1)[-1].lower() if "." in f.name else ""
        if ext not in ALLOWED_EXTENSIONS: raise ValidationError("Unsupported file format.")
        if f.size > settings.MAX_UPLOAD_BYTES: raise ValidationError("Maximum file size is 25 MB.")
        allowed, warning = upload_is_allowed(f.size)
        if not allowed: raise ValidationError(warning)
        return f

class SiteSettingsForm(forms.ModelForm):
    new_shared_password = forms.CharField(required=False, widget=forms.PasswordInput, label="Change shared website password (leave blank to keep current)")
    class Meta:
        model = SiteConfiguration
        fields = ["require_uppercase", "require_lowercase", "require_number", "require_special", "maintenance_mode", "maintenance_message", "allow_active_exams_during_maintenance", "site_logo", "background_music", "new_shared_password"]
        widgets = {"maintenance_message": forms.Textarea(attrs={"rows": 2})}
    def clean_new_shared_password(self):
        value = self.cleaned_data.get("new_shared_password", "")
        if value and len(value) < 8:
            raise ValidationError("Shared password must be at least 8 characters.")
        return value
    def clean(self):
        data = super().clean()
        value = data.get("new_shared_password", "")
        if value:
            for field, test, label in [
                ("require_uppercase", str.isupper, "an uppercase letter"),
                ("require_lowercase", str.islower, "a lowercase letter"),
                ("require_number", str.isdigit, "a number"),
                ("require_special", lambda c: not c.isalnum(), "a special character"),
            ]:
                required = data.get(field, getattr(self.instance, field, False))
                if required and not any(test(ch) for ch in value):
                    self.add_error("new_shared_password", f"Include at least {label} in the shared password.")
        return data
    def clean_site_logo(self):
        upload = self.cleaned_data.get("site_logo")
        if upload:
            _validate_uploaded_extension(upload, ALLOWED_IMAGE_EXTENSIONS, "logo image")
            if upload.size > settings.MAX_UPLOAD_BYTES: raise ValidationError("Maximum upload size is 25 MB.")
            allowed, warning = upload_is_allowed(upload.size)
            if not allowed: raise ValidationError(warning)
        return upload
    def clean_background_music(self):
        upload = self.cleaned_data.get("background_music")
        if upload:
            _validate_uploaded_extension(upload, ALLOWED_AUDIO_EXTENSIONS, "audio")
            if upload.size > settings.MAX_UPLOAD_BYTES: raise ValidationError("Maximum upload size is 25 MB.")
            allowed, warning = upload_is_allowed(upload.size)
            if not allowed: raise ValidationError(warning)
        return upload

class RecheckForm(forms.Form):
    explanation = forms.CharField(widget=forms.Textarea(attrs={"rows": 3}), label="Why should this answer be rechecked?")


class InitialSetupForm(forms.Form):
    setup_token = forms.CharField(widget=forms.PasswordInput, label="One-time setup token")
    shared_password = forms.CharField(widget=forms.PasswordInput, min_length=8, label="Shared website-entry password")
    shared_password_confirm = forms.CharField(widget=forms.PasswordInput, min_length=8, label="Confirm shared password")
    owner_password = forms.CharField(widget=forms.PasswordInput, min_length=8, label="Aman Alam's portal password")
    owner_password_confirm = forms.CharField(widget=forms.PasswordInput, min_length=8, label="Confirm Owner password")
    fatima_password = forms.CharField(widget=forms.PasswordInput, min_length=8, label="Fatima Ambreen's portal password")
    sabreen_password = forms.CharField(widget=forms.PasswordInput, min_length=8, label="Sabreen Jabeen's portal password")

    def clean(self):
        data = super().clean()
        if data.get("shared_password") != data.get("shared_password_confirm"):
            self.add_error("shared_password_confirm", "The shared passwords do not match.")
        if data.get("owner_password") != data.get("owner_password_confirm"):
            self.add_error("owner_password_confirm", "The Owner passwords do not match.")
        return data
