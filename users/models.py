from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from django.utils import timezone


class User(models.Model):
    username = models.CharField(max_length=150, unique=True)
    email = models.EmailField(unique=True)
    first_name = models.CharField(max_length=30)
    last_name = models.CharField(max_length=30)
    date_joined = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.username


class AccountProfile(models.Model):
    class Role(models.TextChoices):
        INTERNAL = "INTERNAL", "Internal"
        COMPANY = "COMPANY", "Company"

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        related_name="profile",
        on_delete=models.CASCADE,
    )
    display_name = models.CharField(max_length=120)
    role = models.CharField(max_length=20, choices=Role.choices, default=Role.COMPANY)
    company_name = models.CharField(max_length=150, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.display_name} ({self.role})"


class TransportOrder(models.Model):
    class Status(models.TextChoices):
        PLACED = "PLACED", "Placed"
        BILLED = "BILLED", "Billed"
        CLOSED = "CLOSED", "Closed"

    class InvoiceStatus(models.TextChoices):
        OPEN = "OPEN", "Open"
        CLOSED = "CLOSED", "Closed"

    truck_number = models.CharField(max_length=32)
    destination = models.CharField(max_length=120)
    secondary_instruction = models.CharField(max_length=240, blank=True)
    loading_date = models.DateField()
    hpa = models.CharField(max_length=120)
    company_invoice_number = models.CharField(max_length=64, unique=True)
    bill_number = models.CharField(max_length=64, blank=True)
    status = models.CharField(
        max_length=10, choices=Status.choices, default=Status.PLACED
    )
    total_amount = models.DecimalField(max_digits=12, decimal_places=2)
    advance_amount = models.DecimalField(
        max_digits=12, decimal_places=2, default=Decimal("0.00")
    )
    balance_amount = models.DecimalField(
        max_digits=12, decimal_places=2, default=Decimal("0.00")
    )
    advance_paid_date = models.DateField(null=True, blank=True)
    balance_paid_date = models.DateField(null=True, blank=True)
    proof_of_delivery_received = models.BooleanField(default=False)
    proof_received_at = models.DateField(null=True, blank=True)
    invoice_status = models.CharField(
        max_length=10, choices=InvoiceStatus.choices, default=InvoiceStatus.OPEN
    )
    locked_at = models.DateTimeField(null=True, blank=True)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-created_at",)
        constraints = [
            models.UniqueConstraint(
                fields=["truck_number", "loading_date"],
                name="unique_truck_loading_day",
            )
        ]

    def __str__(self):
        return f"{self.truck_number} - {self.company_invoice_number}"

    @property
    def billing_pending(self) -> bool:
        return not self.bills.filter(bill_type=Bill.Type.PRIMARY, is_original=True).exists()

    @property
    def pending_amount(self) -> Decimal:
        paid = self.bills.aggregate(total=models.Sum("company_paid_amount")).get("total")
        paid = paid or Decimal("0.00")
        pending = self.total_amount - paid
        return pending if pending > Decimal("0.00") else Decimal("0.00")

    def lock_invoice(self):
        if self.pending_amount > Decimal("0.00"):
            raise ValidationError("Cannot close invoice while amounts are pending.")
        self.invoice_status = self.InvoiceStatus.CLOSED
        self.status = self.Status.CLOSED
        self.locked_at = timezone.now()
        self.save(update_fields=["invoice_status", "status", "locked_at", "updated_at"])

    def clean(self):
        if self.advance_amount < Decimal("0.00") or self.balance_amount < Decimal("0.00"):
            raise ValidationError("Payments cannot be negative.")
        if self.advance_amount + self.balance_amount > self.total_amount:
            raise ValidationError("Advance plus balance cannot exceed total amount.")


class Bill(models.Model):
    class Type(models.TextChoices):
        PRIMARY = "PRIMARY", "Primary"
        SECONDARY = "SECONDARY", "Secondary"
        INCENTIVE = "INCENTIVE", "Incentive"

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "Draft"
        ISSUED = "ISSUED", "Issued"
        PAID = "PAID", "Paid"

    order = models.ForeignKey(
        TransportOrder, related_name="bills", on_delete=models.PROTECT
    )
    bill_type = models.CharField(max_length=10, choices=Type.choices)
    billed_amount = models.DecimalField(max_digits=12, decimal_places=2)
    company_paid_amount = models.DecimalField(
        max_digits=12, decimal_places=2, default=Decimal("0.00")
    )
    company_paid_date = models.DateField(null=True, blank=True)
    difference_note = models.TextField(blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.DRAFT)
    is_original = models.BooleanField(default=True)
    replaces = models.ForeignKey(
        "self", related_name="revisions", null=True, blank=True, on_delete=models.PROTECT
    )
    visible_to_company = models.BooleanField(default=True)
    secondary_destination = models.CharField(max_length=120, blank=True)
    incentive_description = models.CharField(max_length=255, blank=True)
    generated_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-generated_at",)
        constraints = [
            models.UniqueConstraint(
                fields=["order"],
                condition=Q(bill_type="PRIMARY") & Q(is_original=True),
                name="one_primary_bill_per_order",
            )
        ]

    def __str__(self):
        return f"{self.bill_type} - {self.order.company_invoice_number}"

    @property
    def difference_amount(self) -> Decimal:
        return self.company_paid_amount - self.billed_amount

    def mark_company_payment(self, amount: Decimal, paid_date):
        if amount < Decimal("0.00"):
            raise ValidationError("Company paid amount cannot be negative.")
        self.company_paid_amount = amount
        self.company_paid_date = paid_date
        self.status = self.Status.PAID if amount >= self.billed_amount else self.Status.ISSUED
        self.save(update_fields=["company_paid_amount", "company_paid_date", "status", "updated_at"])


class TruckPayment(models.Model):
    class PaymentType(models.TextChoices):
        ADVANCE = "ADVANCE", "Advance"
        BALANCE = "BALANCE", "Balance"

    order = models.ForeignKey(
        TransportOrder, related_name="truck_payments", on_delete=models.PROTECT
    )
    payment_type = models.CharField(max_length=10, choices=PaymentType.choices)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    paid_on = models.DateField()
    reference = models.CharField(max_length=120, blank=True)
    note = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-paid_on", "-created_at")

    def __str__(self):
        return f"{self.payment_type} {self.amount} for {self.order.company_invoice_number}"

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        order = self.order
        update_fields = []
        if self.payment_type == self.PaymentType.ADVANCE:
            if not order.advance_paid_date:
                order.advance_paid_date = self.paid_on
                update_fields.append("advance_paid_date")
            if order.advance_amount == Decimal("0.00"):
                order.advance_amount = self.amount
                update_fields.append("advance_amount")
        else:
            if not order.balance_paid_date:
                order.balance_paid_date = self.paid_on
                update_fields.append("balance_paid_date")
            if order.balance_amount == Decimal("0.00"):
                order.balance_amount = self.amount
                update_fields.append("balance_amount")

        if order.status == TransportOrder.Status.PLACED and order.bills.exists():
            order.status = TransportOrder.Status.BILLED
            update_fields.append("status")

        if update_fields:
            update_fields.append("updated_at")
            order.save(update_fields=update_fields)
    