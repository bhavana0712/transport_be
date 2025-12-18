from decimal import Decimal

from django.contrib.auth import get_user_model
from django.urls import reverse
from rest_framework import status
from rest_framework.authtoken.models import Token
from rest_framework.test import APITestCase

from .models import AccountProfile, Bill, TransportOrder


class TransportWorkflowTests(APITestCase):
	def setUp(self):
		user_model = get_user_model()
		self.user = user_model.objects.create_user(
			username="ops", email="ops@example.com", password="pass1234", first_name="Ops"
		)
		AccountProfile.objects.create(
			user=self.user,
			display_name="Ops User",
			role=AccountProfile.Role.INTERNAL,
			company_name="Acme Logistics",
		)
		token = Token.objects.create(user=self.user)
		self.client.credentials(HTTP_AUTHORIZATION=f"Token {token.key}")
		self.order_payload = {
			"truck_number": "TS09AB1234",
			"destination": "Hyderabad",
			"loading_date": "2025-01-10",
			"hpa": "HPA-001",
			"company_invoice_number": "INV-001",
			"bill_number": "BILL-001",
			"total_amount": "60000.00",
			"advance_amount": "10000.00",
			"balance_amount": "50000.00",
		}
		response = self.client.post("/api/orders/", self.order_payload, format="json")
		self.assertEqual(response.status_code, status.HTTP_201_CREATED)
		self.order_id = response.data["id"]

	def _mark_proof(self):
		url = reverse("orders-record-proof", args=[self.order_id])
		resp = self.client.post(url, {"proof_received_at": "2025-01-15"}, format="json")
		self.assertEqual(resp.status_code, status.HTTP_200_OK)

	def test_primary_bill_requires_proof_before_creation(self):
		bill_payload = {
			"order": self.order_id,
			"bill_type": Bill.Type.PRIMARY,
			"billed_amount": "60000.00",
		}
		response = self.client.post("/api/bills/", bill_payload, format="json")
		self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
		self._mark_proof()
		response = self.client.post("/api/bills/", bill_payload, format="json")
		self.assertEqual(response.status_code, status.HTTP_201_CREATED)

	def test_duplicate_primary_bill_blocked(self):
		self._mark_proof()
		bill_payload = {
			"order": self.order_id,
			"bill_type": Bill.Type.PRIMARY,
			"billed_amount": "60000.00",
		}
		first = self.client.post("/api/bills/", bill_payload, format="json")
		self.assertEqual(first.status_code, status.HTTP_201_CREATED)
		duplicate = self.client.post("/api/bills/", bill_payload, format="json")
		self.assertEqual(duplicate.status_code, status.HTTP_400_BAD_REQUEST)

	def test_invoice_close_requires_no_pending_amount(self):
		self._mark_proof()
		bill = Bill.objects.create(
			order=TransportOrder.objects.get(id=self.order_id),
			bill_type=Bill.Type.PRIMARY,
			billed_amount=Decimal("60000.00"),
		)
		close_url = reverse("orders-close-invoice", args=[self.order_id])
		response = self.client.post(close_url, format="json")
		self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
		bill.mark_company_payment(amount=Decimal("60000.00"), paid_date=bill.generated_at.date())
		response = self.client.post(close_url, format="json")
		self.assertEqual(response.status_code, status.HTTP_200_OK)

	def test_truck_payment_sets_payment_dates(self):
		payment_payload = {
			"order": self.order_id,
			"payment_type": "ADVANCE",
			"amount": "10000.00",
			"paid_on": "2025-01-08",
		}
		response = self.client.post("/api/truck-payments/", payment_payload, format="json")
		self.assertEqual(response.status_code, status.HTTP_201_CREATED)
		order = TransportOrder.objects.get(id=self.order_id)
		self.assertEqual(str(order.advance_amount), "10000.00")
		self.assertEqual(str(order.balance_amount), "50000.00")
		self.assertEqual(str(order.advance_paid_date), "2025-01-08")
