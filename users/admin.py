from django.contrib import admin

from .models import AccountProfile, Bill, TransportOrder, TruckPayment


@admin.register(AccountProfile)
class AccountProfileAdmin(admin.ModelAdmin):
	list_display = ("display_name", "role", "company_name", "user_email")
	search_fields = ("display_name", "user__email", "company_name")

	@staticmethod
	def user_email(obj):
		return obj.user.email


@admin.register(TransportOrder)
class TransportOrderAdmin(admin.ModelAdmin):
	list_display = (
		"truck_number",
		"destination",
		"loading_date",
		"company_invoice_number",
		"status",
		"invoice_status",
		"billing_pending",
	)
	search_fields = ("truck_number", "company_invoice_number", "destination")
	list_filter = ("status", "invoice_status", "loading_date")


@admin.register(Bill)
class BillAdmin(admin.ModelAdmin):
	list_display = (
		"bill_type",
		"order",
		"billed_amount",
		"company_paid_amount",
		"status",
		"is_original",
	)
	list_filter = ("bill_type", "status", "is_original")
	search_fields = ("order__company_invoice_number",)


@admin.register(TruckPayment)
class TruckPaymentAdmin(admin.ModelAdmin):
	list_display = (
		"order",
		"payment_type",
		"amount",
		"paid_on",
	)
	list_filter = ("payment_type",)
	search_fields = ("order__company_invoice_number",)
