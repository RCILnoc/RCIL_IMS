from django import forms
from accounts.forms import BootstrapFormMixin
from .models import GeneratedReport


class GeneratedReportUpdateForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = GeneratedReport
        fields = ['title', 'summary_notes', 'is_shared_with_viewers']
        labels = {
            'title': 'Report Title',
            'summary_notes': 'Summary Notes',
            'is_shared_with_viewers': 'Share with Viewer Users',
        }
        widgets = {
            'summary_notes': forms.Textarea(attrs={'rows': 4, 'placeholder': 'Enter analysis highlights or operational remarks...'}),
        }
