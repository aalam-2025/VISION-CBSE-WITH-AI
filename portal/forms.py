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

STIMULUS_TYPES = {"CASE_BASED", "SOURCE_BASED", "DATA_INTERPRETATION", "DIAGRAM_BASED"}
SUPPORTED_RESPONSE_TYPES = {
    "SINGLE_MCQ", "MULTI_MCQ", "TRUE_FALSE", "FILL_BLANK",
    "ONE_WORD", "VERY_SHORT", "SHORT", "LONG", "NUMERICAL",
    "MATH_EXPRESSION", "STEPWISE", "CUSTOM",
}
WRITTEN_TYPES = {"VERY_SHORT", "SHORT", "LONG", "CUSTOM", "STEPWISE", "MATH_EXPRESSION"}


def _read_json_field(form, source, target, default):
    raw = form.cleaned_data.get(source, "")
    if isinstance(raw, (dict, list)):
        return raw
    raw = (raw or "").strip()
    if not raw:
        return default
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        form.add_error(source, "The question editor could not read this data. Please review the answer fields.")
        return default


def _valid_step_definitions(steps, maximum_marks=None):
    """Return whether stepwise rubric rows have valid labels and mark allocations."""
    from decimal import Decimal, InvalidOperation
    if not isinstance(steps, list) or not 2 <= len(steps) <= 12:
        return False
    total = Decimal("0")
    for step in steps:
        if not isinstance(step, dict) or not str(step.get("label", "")).strip():
            return False
        try:
            marks = Decimal(str(step.get("marks", 0)))
            if not marks.is_finite() or marks < 0:
                return False
            total += marks
        except (InvalidOperation, TypeError, ValueError):
            return False
    try:
        maximum = Decimal(str(maximum_marks)) if maximum_marks is not None else None
    except (InvalidOperation, TypeError, ValueError):
        maximum = None
    return maximum is None or total <= maximum


def _validate_question_payload(form, question_type, options, correct, data, image=None, passage=""):
    """Validate structured answer data used by the visual question builder."""
    if not isinstance(options, list):
        form.add_error("options_json", "Options must be a list of choices.")
        options = []
    if not isinstance(data, dict):
        form.add_error("question_data_json", "Question settings must be an object.")
        data = {}

    # Old records continue to use their original JSON layout. Strict validation
    # applies to records created by this version of the visual editor.
    modern = data.get("schema_version") == 2
    if not isinstance(correct, dict) and not (isinstance(correct, list) and not modern):
        form.add_error("correct_answer_json", "The answer key must be an object.")
        correct = {}
    if modern:
        keys = [str(item.get("key", "")).strip() for item in options if isinstance(item, dict)]
        if len(keys) != len(options) or any(not key for key in keys):
            form.add_error("options_json", "Every answer option needs a label and valid text.")
        elif len(keys) != len(set(keys)):
            form.add_error("options_json", "Every option must have a unique label.")

        if question_type in {"SINGLE_MCQ", "MULTI_MCQ", "ASSERTION_REASON"}:
            if question_type == "ASSERTION_REASON":
                if not str(data.get("assertion", "")).strip() or not str(data.get("reason", "")).strip():
                    form.add_error("question_data_json", "Enter both the Assertion and the Reason separately.")
                if len(options) != 4 or {str(item.get("key", "")) for item in options if isinstance(item, dict)} != {"A", "B", "C", "D"}:
                    form.add_error("options_json", "Assertion–Reason must use the four standard answer choices A, B, C and D.")
            if len(options) < 2 or any(not isinstance(x, dict) or not str(x.get("text", "")).strip() for x in options):
                form.add_error("options_json", "Add at least two options and enter text for each one.")
            if question_type in {"SINGLE_MCQ", "ASSERTION_REASON"}:
                if correct.get("value") not in keys:
                    form.add_error("correct_answer_json", "Select exactly one correct option.")
            else:
                values = correct.get("values", [])
                if not isinstance(values, list) or not values or any(v not in keys for v in values) or len(values) != len(set(values)):
                    form.add_error("correct_answer_json", "Select one or more distinct valid correct options.")

        elif question_type == "TRUE_FALSE":
            correct_value = str(correct.get("value", ""))
            if correct_value not in {"True", "False"}:
                form.add_error("correct_answer_json", "Choose True or False as the correct answer.")

        elif question_type == "MATCH_COLUMNS":
            left = data.get("column_a", [])
            right = data.get("column_b", [])
            pairs = correct.get("pairs", {})
            if not isinstance(left, list): left = []
            if not isinstance(right, list): right = []
            left_keys = {str(x.get("key", "")) for x in left if isinstance(x, dict)}
            right_keys = {str(x.get("key", "")) for x in right if isinstance(x, dict)}
            left_valid = all(isinstance(x, dict) and str(x.get("key", "")).strip() and str(x.get("text", "")).strip() for x in left)
            right_valid = all(isinstance(x, dict) and str(x.get("key", "")).strip() and str(x.get("text", "")).strip() for x in right)
            if (len(left) < 2 or len(right) < 2 or len(left) > 10 or len(right) > 10 or
                not left_valid or not right_valid or len(left_keys) != len(left) or len(right_keys) != len(right)):
                form.add_error("question_data_json", "Match the Columns needs 2–10 complete, uniquely labelled items in each column.")
            if (not isinstance(pairs, dict) or set(pairs.keys()) != left_keys or
                any(k not in left_keys or v not in right_keys for k, v in pairs.items()) or
                len(set(pairs.values())) != len(pairs)):
                form.add_error("correct_answer_json", "Provide one distinct, valid Column B match for every item in Column A.")

        elif question_type == "FILL_BLANK":
            try:
                count = int(data.get("blank_count", 0))
            except (TypeError, ValueError):
                count = 0
            blanks = correct.get("blanks", [])
            if count < 1 or count > 10:
                form.add_error("question_data_json", "Add between 1 and 10 blanks to the question.")
            if not isinstance(blanks, list) or len(blanks) != count or any(not str(x).strip() for x in blanks):
                form.add_error("correct_answer_json", "Enter one correct answer for each blank.")

        elif question_type in STIMULUS_TYPES:
            if not str(passage or "").strip() and question_type not in {"DIAGRAM_BASED", "DATA_INTERPRETATION"}:
                form.add_error("passage", "Add the passage, source or case material for this question.")
            response_type = data.get("response_type", "SHORT")
            if not isinstance(response_type, str) or response_type not in SUPPORTED_RESPONSE_TYPES:
                form.add_error("question_data_json", "Choose a supported response format for this stimulus question.")
                response_type = "SHORT"
            if question_type == "DATA_INTERPRETATION":
                table = data.get("table", {})
                headers = table.get("headers", []) if isinstance(table, dict) else []
                rows = table.get("rows", []) if isinstance(table, dict) else []
                if (not isinstance(headers, list) or not isinstance(rows, list) or len(headers) < 2 or len(headers) > 8 or
                    any(not str(head).strip() for head in headers) or not rows or len(rows) > 30 or
                    any(not isinstance(row, list) or len(row) != len(headers) or any(not str(cell).strip() for cell in row) for row in rows)):
                    form.add_error("question_data_json", "Add a complete data table with 2–8 headings and 1–30 rows. Every cell must contain a value.")
            if question_type == "DIAGRAM_BASED" and not image:
                form.add_error("image", "Upload the diagram or image used by this question.")
            if response_type in {"SINGLE_MCQ", "MULTI_MCQ"} and (len(options) < 2 or len(options) > 8 or any(not isinstance(x, dict) or not str(x.get("text", "")).strip() for x in options)):
                form.add_error("options_json", "Add 2–8 complete answer options.")
            if response_type == "SINGLE_MCQ" and correct.get("value") not in [str(x.get("key")) for x in options if isinstance(x, dict)]:
                form.add_error("correct_answer_json", "Select the correct option.")
            if response_type == "MULTI_MCQ":
                values = correct.get("values", [])
                valid_keys = {str(x.get("key")) for x in options if isinstance(x, dict)}
                if not isinstance(values, list) or not values or any(v not in valid_keys for v in values) or len(values) != len(set(values)):
                    form.add_error("correct_answer_json", "Select one or more distinct valid correct options.")
            if response_type == "FILL_BLANK":
                try:
                    count = int(data.get("blank_count", 0))
                except (TypeError, ValueError):
                    count = 0
                blanks = correct.get("blanks", [])
                if count < 1 or count > 10 or not isinstance(blanks, list) or len(blanks) != count or any(not str(x).strip() for x in blanks):
                    form.add_error("correct_answer_json", "Enter one correct answer for each blank.")
            if response_type == "NUMERICAL":
                try:
                    from decimal import Decimal, InvalidOperation
                    numeric_value = Decimal(str(correct.get("value", "")))
                    if not numeric_value.is_finite(): raise InvalidOperation
                except (InvalidOperation, TypeError, ValueError):
                    form.add_error("correct_answer_json", "Enter a valid finite numerical answer.")
            if response_type == "TRUE_FALSE" and str(correct.get("value", "")) not in {"True", "False"}:
                form.add_error("correct_answer_json", "Choose True or False as the correct answer.")
            if response_type == "ONE_WORD" and not str(correct.get("value", "")).strip():
                form.add_error("correct_answer_json", "Enter the expected one-word answer.")
            if response_type == "MATH_EXPRESSION" and not str(correct.get("expression", correct.get("value", ""))).strip():
                form.add_error("correct_answer_json", "Enter the expected mathematical expression.")
            if response_type == "STEPWISE":
                if not _valid_step_definitions(data.get("steps", []), form.cleaned_data.get("marks")):
                    form.add_error("question_data_json", "Add 2–12 labelled solution steps with valid, non-negative mark allocations.")

        elif question_type == "NUMERICAL":
            value = correct.get("value", "")
            try:
                from decimal import Decimal, InvalidOperation
                numeric_value = Decimal(str(value))
                if not numeric_value.is_finite(): raise InvalidOperation
            except (InvalidOperation, TypeError, ValueError):
                form.add_error("correct_answer_json", "Enter a valid finite numerical answer.")

        elif question_type == "MATH_EXPRESSION":
            if not str(correct.get("expression", correct.get("value", ""))).strip():
                form.add_error("correct_answer_json", "Enter the expected mathematical expression.")

        elif question_type == "STEPWISE":
            if not _valid_step_definitions(data.get("steps", []), form.cleaned_data.get("marks")):
                form.add_error("question_data_json", "Add 2–12 labelled solution steps with valid, non-negative mark allocations.")

        elif question_type in {"ONE_WORD", "VERY_SHORT", "SHORT", "LONG"}:
            if question_type == "ONE_WORD" and not str(correct.get("value", "")).strip():
                form.add_error("correct_answer_json", "Enter the expected one-word answer.")

    return options, correct, data


class QuestionForm(forms.ModelForm):
    options_json = forms.CharField(required=False, widget=forms.HiddenInput())
    correct_answer_json = forms.CharField(required=False, widget=forms.HiddenInput())
    question_data_json = forms.CharField(required=False, widget=forms.HiddenInput())

    class Meta:
        model = Question
        fields = ["subject", "class_name", "chapter", "topic", "question_type", "text", "passage", "image", "case_group", "marks", "negative_marks", "positive_per_correct_option", "deduction_per_wrong_option", "evaluation_mode", "numerical_tolerance"]
        widgets = {"question_type": forms.HiddenInput(), "text": forms.Textarea(attrs={"rows": 4}), "passage": forms.Textarea(attrs={"rows": 4})}
        labels = {"case_group": "Linked case / source group (optional)"}

    def __init__(self, *args, **kwargs):
        instance = kwargs.get("instance")
        super().__init__(*args, **kwargs)
        if instance and instance.pk:
            self.fields["options_json"].initial = json.dumps(instance.options or [], ensure_ascii=False)
            self.fields["correct_answer_json"].initial = json.dumps(instance.correct_answer or {}, ensure_ascii=False)
            self.fields["question_data_json"].initial = json.dumps(instance.question_data or {}, ensure_ascii=False)
        else:
            self.fields["options_json"].initial = "[]"
            self.fields["correct_answer_json"].initial = "{}"
            self.fields["question_data_json"].initial = "{}"
        self.fields["evaluation_mode"].help_text = "Automatic where an exact answer can be checked safely; otherwise manual review is used."

    def clean_image(self):
        image = self.cleaned_data.get("image")
        if image:
            _validate_uploaded_extension(image, ALLOWED_IMAGE_EXTENSIONS, "image")
            if image.size > settings.MAX_UPLOAD_BYTES:
                raise ValidationError("Maximum upload size is 25 MB.")
            allowed, warning = upload_is_allowed(image.size)
            if not allowed:
                raise ValidationError(warning)
        return image

    def clean(self):
        cleaned = super().clean()
        options = _read_json_field(self, "options_json", "options", [])
        correct = _read_json_field(self, "correct_answer_json", "correct_answer", {})
        data = _read_json_field(self, "question_data_json", "question_data", {})
        qtype = cleaned.get("question_type")
        if not isinstance(data, dict):
            data = {}
        if qtype == "TRUE_FALSE" and data.get("schema_version") == 2 and not options:
            options = [{"key": "True", "text": "True"}, {"key": "False", "text": "False"}]
        options, correct, data = _validate_question_payload(
            self, qtype, options, correct, data, cleaned.get("image"), cleaned.get("passage", "")
        )
        cleaned["options"] = options
        cleaned["correct_answer"] = correct
        cleaned["question_data"] = data
        if qtype == "FILL_BLANK" and data.get("schema_version") == 2:
            marker_count = (cleaned.get("text", "") or "").count("[[blank]]")
            try:
                expected_markers = int(data.get("blank_count", 0) or 0)
            except (TypeError, ValueError):
                expected_markers = 0
            if marker_count and marker_count != expected_markers:
                self.add_error("text", "The number of [[blank]] markers must match the configured answer blanks. You can also leave the prompt without markers and use the numbered answer fields below it.")
        if qtype in STIMULUS_TYPES and data.get("response_type") == "FILL_BLANK" and data.get("schema_version") == 2:
            marker_count = (cleaned.get("text", "") or "").count("[[blank]]")
            try:
                expected_markers = int(data.get("blank_count", 0) or 0)
            except (TypeError, ValueError):
                expected_markers = 0
            if marker_count and marker_count != expected_markers:
                self.add_error("text", "The number of [[blank]] markers must match the configured answer blanks. You can also leave the prompt without markers and use the numbered answer fields below it.")
        # Objective and exact-value questions can be machine-checked. Essay-like
        # and symbolic work defaults to manual review unless explicitly changed.
        if qtype in WRITTEN_TYPES or (qtype in STIMULUS_TYPES and data.get("response_type") in {"SHORT", "LONG", "VERY_SHORT", "CUSTOM", "MATH_EXPRESSION", "STEPWISE"}):
            cleaned["evaluation_mode"] = "MANUAL"
        return cleaned

    def save(self, commit=True):
        obj = super().save(commit=False)
        obj.options = self.cleaned_data.get("options", [])
        obj.correct_answer = self.cleaned_data.get("correct_answer", {})
        obj.question_data = self.cleaned_data.get("question_data", {})
        if commit:
            obj.save()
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
    options_json = forms.CharField(required=False, widget=forms.HiddenInput())
    correct_answer_json = forms.CharField(required=False, widget=forms.HiddenInput())
    question_data_json = forms.CharField(required=False, widget=forms.HiddenInput())

    class Meta:
        model = ExamQuestion
        fields = ["section", "question_type", "text", "passage", "image", "case_group", "marks", "negative_marks", "positive_per_correct_option", "deduction_per_wrong_option", "evaluation_mode", "numerical_tolerance"]
        widgets = {"question_type": forms.HiddenInput(), "text": forms.Textarea(attrs={"rows": 3}), "passage": forms.Textarea(attrs={"rows": 4})}

    def clean_image(self):
        image = self.cleaned_data.get("image")
        if image:
            _validate_uploaded_extension(image, ALLOWED_IMAGE_EXTENSIONS, "image")
            if image.size > settings.MAX_UPLOAD_BYTES:
                raise ValidationError("Maximum upload size is 25 MB.")
            allowed, warning = upload_is_allowed(image.size)
            if not allowed:
                raise ValidationError(warning)
        return image

    def clean(self):
        cleaned = super().clean()
        options = _read_json_field(self, "options_json", "options", [])
        correct = _read_json_field(self, "correct_answer_json", "correct_answer", {})
        data = _read_json_field(self, "question_data_json", "question_data", {})
        options, correct, data = _validate_question_payload(
            self, cleaned.get("question_type"), options, correct, data,
            cleaned.get("image"), cleaned.get("passage", "")
        )
        cleaned["options"] = options
        cleaned["correct_answer"] = correct
        cleaned["question_data"] = data
        qtype = cleaned.get("question_type")
        if (qtype == "FILL_BLANK" or (qtype in STIMULUS_TYPES and data.get("response_type") == "FILL_BLANK")) and data.get("schema_version") == 2:
            marker_count = (cleaned.get("text", "") or "").count("[[blank]]")
            try:
                expected_markers = int(data.get("blank_count", 0) or 0)
            except (TypeError, ValueError):
                expected_markers = 0
            if marker_count and marker_count != expected_markers:
                self.add_error("text", "The number of [[blank]] markers must match the configured answer blanks. You can also leave the prompt without markers and use the numbered answer fields below it.")
        qtype = cleaned.get("question_type")
        if qtype in WRITTEN_TYPES or (qtype in STIMULUS_TYPES and data.get("response_type") in {"SHORT", "LONG", "VERY_SHORT", "CUSTOM", "MATH_EXPRESSION", "STEPWISE"}):
            cleaned["evaluation_mode"] = "MANUAL"
        return cleaned

    def save(self, commit=True):
        obj = super().save(commit=False)
        obj.options = self.cleaned_data.get("options", [])
        obj.correct_answer = self.cleaned_data.get("correct_answer", {})
        obj.question_data = self.cleaned_data.get("question_data", {})
        if commit:
            obj.save()
        return obj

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
