"""The moderation dashboard's counts carry the pending products by category: the queue shows the first hundred
products (photos first), so a moderator picks a category to reach the rest (the 71 alternators behind 9,000 laptops)."""
from rest_framework.test import APIClient


def test_pending_counts_list_products_by_category(moderator, product_factory):
    product_factory(category='laptop', is_approved=False)
    product_factory(category='laptop', is_approved=False)
    product_factory(category='alternator', is_approved=False)
    product_factory(category='alternator', is_approved=True)          # approved: not pending
    api = APIClient()
    api.force_authenticate(moderator)
    data = api.get('/api/products/pending_counts/').json()
    assert data['products'] == 3
    assert data['product_categories'] == [{'category': 'laptop', 'count': 2}, {'category': 'alternator', 'count': 1}]
