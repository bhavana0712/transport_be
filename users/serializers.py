from decimal import Decimal

from rest_framework import serializers

from .models import AccountProfile, Bill, TransportOrder, TruckPayment, User


class UserSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = ["id", "username", "email", "first_name", "last_name", "date_joined"]


class AccountProfileSerializer(serializers.ModelSerializer):
    email = serializers.EmailField(source="user.email", read_only=True)

    class Meta:
        model = AccountProfile
        fields = [
            "id",
            "display_name",
            "email",
            "role",
            "company_name",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ("created_at", "updated_at")


class BillSerializer(serializers.ModelSerializer):
    difference_amount = serializers.SerializerMethodField()

    class Meta:
        model = Bill
        fields = [
            "id",
            "order",
            "bill_type",
            "billed_amount",
            "company_paid_amount",
            "company_paid_date",
            "difference_note",
            "status",
            "is_original",
            "replaces",
            "visible_to_company",
            "secondary_destination",
            "incentive_description",
            "generated_at",
            "updated_at",
            "difference_amount",
        ]
        read_only_fields = (
            "is_original",
            "replaces",
            "visible_to_company",
            "generated_at",
            "updated_at",
            "difference_amount",
        )

    def get_difference_amount(self, obj):
        return obj.difference_amount

    def validate(self, attrs):
        bill_type = attrs.get("bill_type", getattr(self.instance, "bill_type", None))
        order = attrs.get("order", getattr(self.instance, "order", None))
        if not order:
            raise serializers.ValidationError("Order is required for billing.")

        if bill_type == Bill.Type.PRIMARY:
            if not order.proof_of_delivery_received:
                raise serializers.ValidationError(
                    "Primary bill can be generated only after proof of delivery is received."
                )
            existing = Bill.objects.filter(
                order=order, bill_type=Bill.Type.PRIMARY, is_original=True
            )
            if self.instance is None and existing.exists():
                raise serializers.ValidationError("Primary bill already exists for this truck.")
        elif bill_type == Bill.Type.SECONDARY and not attrs.get("secondary_destination"):
            raise serializers.ValidationError(
                "Secondary destination is required for secondary bills."
            )
        elif bill_type == Bill.Type.INCENTIVE and not attrs.get("incentive_description"):
            raise serializers.ValidationError("Incentive description is required for incentives.")

        billed_amount = attrs.get("billed_amount")
        if billed_amount is not None and billed_amount <= Decimal("0.00"):
            raise serializers.ValidationError("Billed amount must be greater than zero.")

        return attrs

    def create(self, validated_data):
        validated_data["is_original"] = True
        validated_data["visible_to_company"] = True
        bill = super().create(validated_data)
        order = bill.order
        if bill.bill_type == Bill.Type.PRIMARY:
            order.status = TransportOrder.Status.BILLED
            order.save(update_fields=["status", "updated_at"])
        return bill


class BillRevisionSerializer(serializers.ModelSerializer):
    class Meta:
        model = Bill
        fields = [
            "id",
            "bill_type",
            "billed_amount",
            "company_paid_amount",
            "company_paid_date",
            "difference_note",
            "secondary_destination",
            "incentive_description",
            "status",
            "visible_to_company",
            "replaces",
            "is_original",
            "generated_at",
            "updated_at",
        ]
        read_only_fields = ("visible_to_company", "replaces", "is_original", "generated_at", "updated_at")

    def create(self, validated_data):
        validated_data.setdefault("is_original", False)
        validated_data.setdefault("visible_to_company", False)
        return Bill.objects.create(**validated_data)


class TruckPaymentSerializer(serializers.ModelSerializer):
    class Meta:
        model = TruckPayment
        fields = [
            "id",
            "order",
            "payment_type",
            "amount",
            "paid_on",
            "reference",
            "note",
            "created_at",
        ]
        read_only_fields = ("created_at",)

    def validate_amount(self, value):
        if value <= Decimal("0.00"):
            raise serializers.ValidationError("Payment amount must be greater than zero.")
        return value


class TransportOrderSerializer(serializers.ModelSerializer):
    billing_pending = serializers.SerializerMethodField()
    pending_amount = serializers.SerializerMethodField()
    bills = BillSerializer(many=True, read_only=True)
    truck_payments = TruckPaymentSerializer(many=True, read_only=True)

    class Meta:
        model = TransportOrder
        fields = [
            "id",
            "truck_number",
            "destination",
            "secondary_instruction",
            "loading_date",
            "hpa",
            "company_invoice_number",
            "bill_number",
            "status",
            "total_amount",
            "advance_amount",
            "balance_amount",
            "advance_paid_date",
            "balance_paid_date",
            "proof_of_delivery_received",
            "proof_received_at",
            "invoice_status",
            "locked_at",
            "notes",
            "created_at",
            "updated_at",
            "billing_pending",
            "pending_amount",
            "bills",
            "truck_payments",
        ]
        read_only_fields = (
            "status",
            "proof_of_delivery_received",
            "proof_received_at",
            "invoice_status",
            "locked_at",
            "created_at",
            "updated_at",
            "billing_pending",
            "pending_amount",
        )

    def validate(self, attrs):
        total = attrs.get("total_amount", getattr(self.instance, "total_amount", Decimal("0.00")))
        advance = attrs.get(
            "advance_amount", getattr(self.instance, "advance_amount", Decimal("0.00"))
        )
        balance = attrs.get(
            "balance_amount", getattr(self.instance, "balance_amount", Decimal("0.00"))
        )
        if total <= Decimal("0.00"):
            raise serializers.ValidationError("Total amount must be greater than zero.")
        if advance < Decimal("0.00") or balance < Decimal("0.00"):
            raise serializers.ValidationError("Advance/balance cannot be negative.")
        if advance + balance > total:
            raise serializers.ValidationError("Advance plus balance cannot exceed total amount.")
        return attrs

    def get_billing_pending(self, obj):
        return obj.billing_pending

    def get_pending_amount(self, obj):
        return obj.pending_amount

    def create(self, validated_data):
        if "balance_amount" not in validated_data or validated_data.get("balance_amount") is None:
            validated_data["balance_amount"] = (
                validated_data["total_amount"] - validated_data.get("advance_amount", Decimal("0.00"))
            )
        return super().create(validated_data)

    def update(self, instance, validated_data):
        if "advance_amount" in validated_data or "balance_amount" in validated_data:
            total = validated_data.get("total_amount", instance.total_amount)
            advance = validated_data.get("advance_amount", instance.advance_amount)
            balance = validated_data.get("balance_amount", instance.balance_amount)
            if advance + balance != total:
                raise serializers.ValidationError(
                    "Total must equal advance plus balance when updating payment structure."
                )
        return super().update(instance, validated_data)
    