from django import forms


class PeriodChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, period):
        return period.option_label
