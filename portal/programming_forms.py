from django import forms
from django.forms import formset_factory
from django.utils import timezone

from .models import ProgrammingAssignment, ProgrammingQuestion, User


class ProgrammingAssignmentForm(forms.ModelForm):
    assigned_students = forms.ModelMultipleChoiceField(
        queryset=User.objects.filter(role="STUDENT", is_active=True).order_by("display_name"),
        widget=forms.CheckboxSelectMultiple,
        required=True,
        label="Assign to students",
    )
    due_at = forms.DateTimeField(
        required=False,
        input_formats=["%Y-%m-%dT%H:%M"],
        widget=forms.DateTimeInput(format="%Y-%m-%dT%H:%M", attrs={"type": "datetime-local"}),
        label="Submission deadline (optional)",
    )

    class Meta:
        model = ProgrammingAssignment
        fields = ["title", "description", "instructions", "due_at", "allow_late_submissions", "assigned_students"]
        widgets = {
            "title": forms.TextInput(attrs={"placeholder": "e.g. Python Fundamentals — Assignment 01"}),
            "description": forms.Textarea(attrs={"rows": 3, "placeholder": "A short introduction for students"}),
            "instructions": forms.Textarea(attrs={"rows": 4, "placeholder": "Explain how students should prepare and submit their code"}),
            "allow_late_submissions": forms.CheckboxInput(),
        }

    def clean_due_at(self):
        value = self.cleaned_data.get("due_at")
        if value and timezone.is_naive(value):
            value = timezone.make_aware(value, timezone.get_current_timezone())
        if value and value <= timezone.now():
            raise forms.ValidationError("The deadline must be in the future.")
        return value


class ProgrammingQuestionForm(forms.ModelForm):
    class Meta:
        model = ProgrammingQuestion
        fields = ["title", "prompt", "instructions", "topic", "difficulty", "marks", "starter_code"]
        widgets = {
            "title": forms.TextInput(attrs={"placeholder": "e.g. Check whether a number is prime"}),
            "prompt": forms.Textarea(attrs={"rows": 4, "placeholder": "Describe the programming problem clearly."}),
            "instructions": forms.Textarea(attrs={"rows": 3, "placeholder": "Input/output requirements, constraints and examples"}),
            "topic": forms.TextInput(attrs={"placeholder": "e.g. Loops and conditions"}),
            "starter_code": forms.Textarea(attrs={"rows": 5, "class": "pw-starter-code", "placeholder": "Optional starter code shown to students"}),
            "marks": forms.NumberInput(attrs={"min": "0.5", "max": "100", "step": "0.5"}),
        }

    def clean_marks(self):
        marks = self.cleaned_data["marks"]
        if marks <= 0:
            raise forms.ValidationError("Marks must be greater than zero.")
        return marks


ProgrammingQuestionFormSet = formset_factory(
    ProgrammingQuestionForm,
    extra=1,
    can_delete=True,
    max_num=50,
    validate_max=True,
)
