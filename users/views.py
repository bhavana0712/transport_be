from datetime import datetime
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError as DjangoValidationError
from django.utils import timezone
from rest_framework import status, viewsets
from rest_framework.authtoken.models import Token
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response

from .models import AccountProfile, Bill, TransportOrder, TruckPayment
from .serializers import (
    AccountProfileSerializer,
    BillRevisionSerializer,
    BillSerializer,
    TransportOrderSerializer,
    TruckPaymentSerializer,
)


def _get_or_create_profile(user):
    defaults = {
        "display_name": user.get_full_name() or user.username or user.email,
        "company_name": "Acme Logistics",
    }
    profile, _ = AccountProfile.objects.get_or_create(user=user, defaults=defaults)
    return profile


class AuthViewSet(viewsets.ViewSet):
    permission_classes = [AllowAny]

    @action(detail=False, methods=["post"], url_path="login")
    def login(self, request):
        email = request.data.get("email", "").strip().lower()
        password = request.data.get("password", "")
        if not email or not password:
            raise ValidationError({"detail": "Email and password are required."})

        UserModel = get_user_model()
        try:
            user = UserModel.objects.get(email__iexact=email)
        except UserModel.DoesNotExist as exc:
            raise ValidationError({"detail": "Invalid credentials."}) from exc

        if not user.check_password(password):
            raise ValidationError({"detail": "Invalid credentials."})

        token, _ = Token.objects.get_or_create(user=user)
        profile = AccountProfileSerializer(_get_or_create_profile(user)).data
        return Response({"token": token.key, "user": profile})

    @action(detail=False, methods=["post"], url_path="logout", permission_classes=[IsAuthenticated])
    def logout(self, request):
        Token.objects.filter(user=request.user).delete()
        return Response(status=status.HTTP_204_NO_CONTENT)

    @action(detail=False, methods=["get"], url_path="me", permission_classes=[IsAuthenticated])
    def me(self, request):
        profile = AccountProfileSerializer(_get_or_create_profile(request.user)).data
        return Response(profile)


class TransportOrderViewSet(viewsets.ModelViewSet):
    queryset = TransportOrder.objects.prefetch_related("bills", "truck_payments")
    serializer_class = TransportOrderSerializer
    permission_classes = [IsAuthenticated]
    LOCKED_FIELDS = {
        "truck_number",
        "destination",
        "hpa",
        "company_invoice_number",
        "bill_number",
        "loading_date",
    }

    def perform_update(self, serializer):
        instance = self.get_object()
        if instance.invoice_status == TransportOrder.InvoiceStatus.CLOSED:
            attempted = set(serializer.validated_data.keys()) & self.LOCKED_FIELDS
            if attempted:
                raise ValidationError(
                    {"detail": f"Invoice is closed; cannot update locked fields: {', '.join(attempted)}"}
                )
        serializer.save()

    @action(detail=True, methods=["post"], url_path="record-proof")
    def record_proof(self, request, pk=None):
        order = self.get_object()
        if order.proof_of_delivery_received:
            raise ValidationError({"detail": "Proof of delivery already recorded."})
        proof_date = request.data.get("proof_received_at")
        if proof_date:
            try:
                proof_date = datetime.strptime(proof_date, "%Y-%m-%d").date()
            except ValueError as exc:
                raise ValidationError({"proof_received_at": "Use YYYY-MM-DD format."}) from exc
        else:
            proof_date = timezone.now().date()
        order.proof_of_delivery_received = True
        order.proof_received_at = proof_date
        order.save(update_fields=["proof_of_delivery_received", "proof_received_at", "updated_at"])
        return Response(self.get_serializer(order).data)

    @action(detail=True, methods=["post"], url_path="close-invoice")
    def close_invoice(self, request, pk=None):
        order = self.get_object()
        if order.invoice_status == TransportOrder.InvoiceStatus.CLOSED:
            raise ValidationError({"detail": "Invoice already closed."})
        try:
            order.lock_invoice()
        except DjangoValidationError as exc:
            detail = getattr(exc, "message", None) or getattr(exc, "messages", exc)
            raise ValidationError({"detail": detail}) from exc
        return Response(self.get_serializer(order).data)

    @action(detail=True, methods=["get"], url_path="status")
    def status_summary(self, request, pk=None):
        order = self.get_object()
        return Response(
            {
                "billing_pending": order.billing_pending,
                "pending_amount": order.pending_amount,
                "advance_paid_date": order.advance_paid_date,
                "balance_paid_date": order.balance_paid_date,
                "invoice_status": order.invoice_status,
                "order_status": order.status,
            }
        )


class BillViewSet(viewsets.ModelViewSet):
    queryset = Bill.objects.select_related("order", "replaces")
    serializer_class = BillSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        qs = super().get_queryset()
        if self.request.query_params.get("internal") == "true":
            return qs
        return qs.filter(visible_to_company=True)

    @action(detail=True, methods=["post"], url_path="revise")
    def revise(self, request, pk=None):
        original = self.get_object()
        if not original.is_original:
            original = original.replaces or original
        payload = request.data.copy()
        payload["bill_type"] = original.bill_type
        payload.setdefault("company_paid_amount", original.company_paid_amount)
        payload.setdefault("company_paid_date", original.company_paid_date)
        serializer = BillRevisionSerializer(data=payload)
        serializer.is_valid(raise_exception=True)
        revision = serializer.save(
            order=original.order,
            replaces=original,
            bill_type=original.bill_type,
            is_original=False,
            visible_to_company=False,
        )
        return Response(BillSerializer(revision).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"], url_path="company-payment")
    def record_company_payment(self, request, pk=None):
        bill = self.get_object()
        amount = request.data.get("amount")
        paid_date = request.data.get("paid_date")
        if amount is None:
            raise ValidationError({"amount": "Amount is required."})
        try:
            amount = Decimal(str(amount))
        except (TypeError, ValueError) as exc:
            raise ValidationError({"amount": "Invalid amount."}) from exc
        if paid_date:
            try:
                paid_date = datetime.strptime(paid_date, "%Y-%m-%d").date()
            except ValueError as exc:
                raise ValidationError({"paid_date": "Use YYYY-MM-DD format."}) from exc
        else:
            paid_date = timezone.now().date()
        try:
            bill.mark_company_payment(amount=amount, paid_date=paid_date)
        except DjangoValidationError as exc:
            detail = getattr(exc, "message", None) or getattr(exc, "messages", exc)
            raise ValidationError({"detail": detail}) from exc
        note = request.data.get("difference_note")
        if note is not None:
            bill.difference_note = note
            bill.save(update_fields=["difference_note", "updated_at"])
        return Response(BillSerializer(bill).data)


class TruckPaymentViewSet(viewsets.ModelViewSet):
    queryset = TruckPayment.objects.select_related("order")
    serializer_class = TruckPaymentSerializer
    permission_classes = [IsAuthenticated]