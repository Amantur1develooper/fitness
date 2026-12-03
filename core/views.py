from datetime import timedelta
from decimal import Decimal
from django.db.models import Q
from django.core.paginator import Paginator
from django.shortcuts import render
from django.shortcuts import render, redirect
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.shortcuts import get_object_or_404, render
from django.http import JsonResponse
from .models import CashOperation, CashRegister, Client, Debt, Membership, MembershipType, Payment, Visit
from django.utils import timezone
from django.shortcuts import render
from .models import Client
from django.contrib.auth.decorators import login_required

from django.shortcuts import render, redirect
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.utils import timezone
from .forms import OneTimeMembershipForm
from .models import Client, Payment, CashRegister, CashOperation
from django.shortcuts import get_object_or_404, render, redirect
from .models import Client
from .forms import ClientEditForm
def login_view(request):
    if request.user.is_authenticated:
        return redirect('client_list')  # Или другой ваш главный URL
    
    if request.method == 'POST':
        username = request.POST.get('username')
        password = request.POST.get('password')
        user = authenticate(request, username=username, password=password)
        
        if user is not None:
            login(request, user)
            next_url = request.GET.get('next', 'client_list')  # Получаем параметр next или используем home
            return redirect(next_url)
        else:
            messages.error(request, 'Неверное имя пользователя или пароль')
    
    return render(request, 'registration/login.html')

@login_required
def logout_view(request):
    logout(request)
    messages.success(request, 'Вы успешно вышли из системы')
    return redirect('client_list')  # Или другой URL после выхода

@login_required
def protected_view(request):
    # Пример защищенного представления
    return render(request, 'protected.html')
# Create your views here.

@login_required
def client_list(request):
    # Получаем параметры поиска из GET-запроса
    search_name = request.GET.get('search_name', '').strip()
    search_card = request.GET.get('search_card', '').strip()

    # Начинаем с базового QuerySet
    clients = Client.objects.filter(is_active=True)

    # Применяем фильтры поиска
    if search_card:
        clients = clients.filter(card_id__icontains=search_card)

    # Сортируем результаты
    clients = clients.order_by('full_name')

    # Поиск по имени или телефону фильтруем в Python: SQLite различает
    # регистр кириллицы, и "айгуль" не находило "Айгуль"
    if search_name:
        query = ' '.join(search_name.split()).casefold()
        clients = [
            c for c in clients
            if query in ' '.join(c.full_name.split()).casefold() or query in (c.phone or '')
        ]

    # По 50 клиентов на страницу, чтобы список не грузился целиком
    page = Paginator(clients, 50).get_page(request.GET.get('page'))

    # Передаем в шаблон
    context = {
        'clients': page,
        'page': page,
        'title': 'Список клиентов',
        'search_name': search_name,
        'search_card': search_card
    }
    return render(request, 'client_list.html', context)

from django.db import transaction

def get_main_cash_register():
    """Получаем или создаем основную кассу"""
    cash_register, created = CashRegister.objects.get_or_create(
        name="Основная касса",
        defaults={'balance': 0}
    )
    return cash_register

from django.shortcuts import render, redirect
from .forms import CardSaleForm, ClientForm, MembershipForm, WithdrawForm
from django.contrib import messages

@login_required
def add_client(request):
    if request.method == 'POST':
        form = ClientForm(request.POST, request.FILES)
        if form.is_valid():
            client = form.save()
            messages.success(request, f'Клиент {client.full_name} успешно добавлен!')
            return redirect('client_detail', client.id)
    else:
        form = ClientForm()
    
    context = {
        'form': form,
        'title': 'Добавить нового клиента'
    }
    return render(request, 'core/client_form.html', context)


@login_required
@transaction.atomic
def check_access(request):
    """Вход по карте: списывает одно посещение и возвращает на главную."""
    if request.method != 'POST':
        return redirect('client_list')

    card_id = (request.POST.get('card_id') or '').strip()
    if not card_id:
        messages.error(request, 'Введите или отсканируйте номер карты')
        return redirect('client_list')

    client = Client.objects.filter(card_id=card_id, is_active=True).first()
    if client is None:
        messages.error(request, f'Карта {card_id}: клиент не найден')
        return redirect('client_list')

    today = timezone.localdate()
    client_memberships = Membership.objects.filter(client=client, is_active=True)
    Membership.unfreeze_expired(client_memberships, today=today)

    membership = (client_memberships.select_for_update()
                  .filter(is_frozen=False, start_date__lte=today,
                          end_date__gte=today, remaining_visits__gt=0)
                  .order_by('end_date').first())

    if membership:
        membership.remaining_visits -= 1
        membership.save(update_fields=['remaining_visits'])
        Visit.objects.create(membership=membership, success=True)
        messages.success(request, f'Вход разрешён: {client.full_name} — {membership.membership_type.name}, '
                                  f'осталось посещений: {membership.remaining_visits} '
                                  f'(до {membership.end_date:%d.%m.%Y})')
        return redirect('client_list')

    # Отказ: объясняем причину и записываем неудачную попытку на последний абонемент
    last = client_memberships.order_by('-end_date').first()
    if last is None:
        reason = 'Нет активного абонемента'
    elif last.is_frozen:
        reason = f'Абонемент заморожен до {last.freeze_end_date:%d.%m.%Y}'
    elif last.start_date > today:
        reason = f'Абонемент начинает действовать с {last.start_date:%d.%m.%Y}'
    elif last.end_date < today:
        reason = f'Абонемент истёк {last.end_date:%d.%m.%Y}'
    elif last.remaining_visits == 0:
        reason = 'Не осталось посещений'
    else:
        reason = 'Нет активного абонемента'

    if last is not None:
        Visit.objects.create(membership=last, success=False, reason=reason)
    messages.error(request, f'Вход запрещён: {client.full_name} — {reason}')
    return redirect('client_list')

from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.db.models import Sum

@transaction.atomic
@login_required
def client_detail(request, pk):
    vizit = Visit.objects.filter()
    client = get_object_or_404(Client, pk=pk)
    cash_register = get_main_cash_register()
    total_debt = Debt.objects.filter(
        client=client, 
        is_paid=False
    ).aggregate(Sum('amount'))['amount__sum'] or 0
    active_memberships = Membership.objects.filter(client=client, is_active=True)
    
    
    if request.method == 'POST' and 'pay_debt' in request.POST:
        amount = Decimal(request.POST.get('debt_payment_amount', 0))
        debt_id = request.POST.get('debt_id')
        payment_method = request.POST.get('payment_method', 'cash')
        
        if amount <= 0:
            messages.error(request, 'Сумма платежа должна быть положительной!')
            return redirect('client_detail', pk=client.id)
        
        try:
            debt = Debt.objects.get(id=debt_id, client=client, is_paid=False)
            
            if amount > debt.amount:
                messages.warning(request, f'Сумма платежа ({amount} сом) превышает сумму долга ({debt.amount} сом). Будет зачислено {debt.amount} сом.')
                amount = debt.amount
            
            # Создаем запись о платеже
            payment = Payment.objects.create(
                membership=debt.membership,
                amount=amount,
                payment_method=payment_method,
                is_debt_payment=True,
                notes=f"Погашение долга #{debt.id}",
                created_by=request.user
            )
            
            # Записываем операцию в кассу
            CashOperation.objects.create(
                cash_register=cash_register,
                operation_type='income',
                amount=amount,
                payment=payment,
                notes=f"Погашение долга #{debt.id}",
                created_by=request.user
            )
            
            # Обновляем долг
            debt.amount -= amount
            if debt.amount <= 0:
                debt.is_paid = True
                messages.success(request, 'Долг полностью погашен!')
            else:
                messages.success(request, f'Частичное погашение долга. Остаток: {debt.amount} сом')
            
            debt.save()
            messages.success(request, f'В кассу зачислено {amount} сом')
            
        except Debt.DoesNotExist:
            messages.error(request, 'Долг не найден или уже погашен!')
        
        return redirect('client_detail', pk=client.id)
    
    
    # Авто-разморозка: если срок заморозки истёк — размораживаем
    Membership.unfreeze_expired(Membership.objects.filter(client=client))

    # Активные абонементы (включая замороженные, у которых мог истечь срок)
    active_memberships = Membership.objects.filter(
        client=client,
        is_active=True,
    ).filter(
        Q(end_date__gte=timezone.localdate()) | Q(is_frozen=True)
    ).order_by('-start_date')
    
    # Все абонементы (для истории)
    all_memberships = Membership.objects.filter(client=client).order_by('-purchase_date')
    
    # Общее количество посещений
    total_visits = Visit.objects.filter(
        membership__client=client,
        success=True
    ).count()
    total_visits2 = Visit.objects.filter(
        membership__client=client,
        success=True
    ).select_related('membership__membership_type').order_by('-visit_time')

    # Отмена ошибочно отмеченного посещения: удаляем визит и возвращаем занятие
    if request.method == 'POST' and 'cancel_visit' in request.POST:
        visit = Visit.objects.filter(
            id=request.POST.get('visit_id'), membership__client=client, success=True
        ).select_related('membership').first()
        if visit is None:
            messages.error(request, 'Посещение не найдено или уже отменено')
        else:
            membership = Membership.objects.select_for_update().get(pk=visit.membership_id)
            visit_time = timezone.localtime(visit.visit_time)
            visit.delete()
            membership.remaining_visits = min(
                membership.remaining_visits + 1, membership.membership_type.visits_number
            )
            membership.save(update_fields=['remaining_visits'])
            messages.success(request, f'Посещение от {visit_time:%d.%m.%Y %H:%M} отменено, '
                                      f'занятие возвращено. Осталось: {membership.remaining_visits}')
        return redirect('client_detail', pk=client.id)

    # Обработка отметки посещения
    if request.method == 'POST' and 'mark_visit' in request.POST:
        membership_id = request.POST.get('membership_id')
        try:
            membership = Membership.objects.select_for_update().get(id=membership_id, client=client)
            if membership.is_frozen:
                messages.warning(request, f'Абонемент заморожен до {membership.freeze_end_date:%d.%m.%Y}. '
                                          f'Чтобы отметить посещение, сначала разморозьте его.')
                return redirect('client_detail', pk=client.id)
            # Защита от двойного нажатия: второе посещение по тому же абонементу в течение 2 минут не засчитываем
            recent = Visit.objects.filter(
                membership=membership, success=True,
                visit_time__gte=timezone.now() - timedelta(minutes=2),
            ).exists()
            if recent:
                messages.warning(request, 'Посещение уже отмечено только что — повторное нажатие не засчитано.')
                return redirect('client_detail', pk=client.id)
            if membership.remaining_visits > 0:
                membership.remaining_visits -= 1
                membership.save()
                Visit.objects.create(
                    membership=membership,
                    success=True
                )
                messages.success(request, 'Посещение успешно отмечено!')
            else:
                Visit.objects.create(
                    membership=membership,
                    success=False,
                    reason="Не осталось посещений"
                )
                messages.warning(request, 'Не осталось посещений по этому абонементу!')
        except Membership.DoesNotExist:
            messages.error(request, 'Абонемент не найден!')
        return redirect('client_detail', pk=client.id)
    
    if request.method == 'POST' and 'add_membership' in request.POST:
        form = MembershipForm(request.POST)
        if form.is_valid():
            membership = form.save(commit=False)
            membership.client = client
            membership.purchase_date = timezone.localdate()
            membership.end_date = membership.start_date + timedelta(days=membership.membership_type.validity_days)
            membership.created_by = request.user
        # Устанавливаем original_price из цены типа абонемента
            membership.original_price = membership.membership_type.price
        
        # Получаем данные из формы
            discount = form.cleaned_data.get('discount_amount') or Decimal('0')
            paid = form.cleaned_data.get('paid_amount') or Decimal('0')
        
        # Рассчитываем сколько должно быть оплачено с учетом скидки
            required_payment = membership.original_price - discount
        
        # Проверки
            if discount > membership.original_price:
                messages.error(request, 'Скидка не может быть больше стоимости абонемента!')
                return redirect('client_detail', pk=client.id)
        
            if paid < 0:
                messages.error(request, 'Оплаченная сумма не может быть отрицательной!')
                return redirect('client_detail', pk=client.id)
        
        # Сохраняем основные данные абонемента
            membership.discount_amount = discount
            membership.paid_amount = paid
            
        
        # Определяем есть ли долг
            has_debt = paid < required_payment
            if has_debt:
                membership.debt_amount = required_payment - paid
        
        # Сначала сохраняем абонемент
            membership.save()
        
        # Теперь создаем долг (если есть), после сохранения абонемента
            if has_debt:
                Debt.objects.create(
                client=client,
                amount=membership.debt_amount,
                membership=membership,  # Теперь membership имеет id
                created_by=request.user,
                description=f"Долг за абонемент {membership.membership_type.name}"
            )
                messages.warning(request, f'Сформирован долг: {membership.debt_amount} сом')
        
        # Создаем запись о платеже
            payment =  Payment.objects.create(
            membership=membership,
            amount=paid,
            payment_method='cash',
            discount_amount=discount,
            created_by=request.user
        )
        # Записываем операцию в кассу
            CashOperation.objects.create(
                cash_register=cash_register,
                operation_type='income',
                amount=paid,
                payment=payment,
                notes=f"Купили абонимент$",
                created_by=request.user
            )
            
            messages.success(request, 'Абонемент успешно добавлен!')
            return redirect('client_detail', pk=client.id)
    
    else:
        form = MembershipForm(initial={
            'paid_amount': 0  # Или другая логика начального значения
        })
   
    active_membership = Membership.objects.filter(
        client=client, 
        is_active=True
    ).first() 
    context = {
        'client': client,
        'total_debt': total_debt,
        'active_membership': active_membership,
        'active_memberships': active_memberships,
        'all_memberships': all_memberships,
        'total_visits': total_visits,
        'total_visits2': total_visits2,
        'form': form,
        'current_date': timezone.localdate(),
    }
    return render(request, 'core/client_detail.html', context)

from django.views.generic import ListView
@login_required
@transaction.atomic
def sell_card(request):
    cash_register = get_main_cash_register()
    
    if request.method == 'POST' and 'sell_card' in request.POST:
        print("__________________________")
        form = CardSaleForm(request.POST)
        if form.is_valid():
            card_sale = form.save(commit=False)
            card_sale.sold_by = request.user
            card_sale.save()
             # Создаем запись о платеже
            payment =  Payment.objects.create(
           
            amount=card_sale.price,
            payment_method='cash',
            notes = 'продажа карты',
            created_by=request.user )
            # Записываем операцию в кассу
            CashOperation.objects.create(
                cash_register=cash_register,
                operation_type='income',
                amount=card_sale.price,
                payment=payment,
                notes=f"Продажа карты #{card_sale.card_number}",
                created_by=request.user
            )
            
            messages.success(request, f'Карта #{card_sale.card_number} продана за {card_sale.price} сом')
            return redirect('sell_card')
    else:
        form = CardSaleForm()
    
    withdraw_form = WithdrawForm()
    last_operations = CashOperation.objects.order_by('-created_at')[:10]
    
    context = {
        'form': form,
        'withdraw_form': withdraw_form,
        'cash_register': cash_register,
        'last_operations': last_operations,
    }
    return render(request, 'core/sell_card.html', context)


class CashOperationsListView(ListView):
    model = CashOperation
    template_name = 'core/cash_operations.html'
    context_object_name = 'operations'
    paginate_by = 50
    
    def get_queryset(self):
        return CashOperation.objects.select_related(
            'cash_register', 'payment', 'created_by'
        ).order_by('-created_at')
    
    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['cash_register'] = get_main_cash_register()
        return context

from django.views.generic import TemplateView
from django.utils import timezone
from datetime import timedelta
from openpyxl import Workbook
from django.http import HttpResponse

class ReportsView(TemplateView):
    template_name = 'core/reports.html'
    
    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        
        # Устанавливаем даты по умолчанию (последние 30 дней)
        end_date = timezone.localdate()
        start_date = end_date - timedelta(days=30)
        
        context['start_date'] = start_date.strftime('%Y-%m-%d')
        context['end_date'] = end_date.strftime('%Y-%m-%d')
        return context
from django.http import JsonResponse

def membership_type_info(request, pk):
    membership_type = get_object_or_404(MembershipType, pk=pk)
    data = {
        'name': membership_type.name,
        'visits_number': membership_type.visits_number,
        'validity_days': membership_type.validity_days,
        'price': str(membership_type.price),
    }
    return JsonResponse(data)


from django.http import HttpResponse
from openpyxl import Workbook
from datetime import timedelta
from django.utils import timezone
from datetime import timedelta

@login_required
def freeze_membership(request, pk):
    membership = get_object_or_404(Membership, pk=pk)
    if request.method == 'POST':
        today = timezone.localdate()
        if membership.is_frozen:
            messages.warning(request, 'Абонемент уже заморожен')
            return redirect('client_detail', pk=membership.client.id)
        if not membership.is_active:
            messages.error(request, 'Нельзя заморозить неактивный абонемент')
            return redirect('client_detail', pk=membership.client.id)
        if membership.end_date < today:
            messages.error(request, 'Нельзя заморозить просроченный абонемент')
            return redirect('client_detail', pk=membership.client.id)

        try:
            freeze_duration = int(request.POST.get('freeze_duration', 7))
        except (ValueError, TypeError):
            messages.error(request, 'Укажите срок заморозки числом')
            return redirect('client_detail', pk=membership.client.id)

        if freeze_duration <= 0:
            messages.error(request, 'Срок заморозки должен быть больше 0 дней')
            return redirect('client_detail', pk=membership.client.id)

        membership.freeze(freeze_duration, today=today)

        messages.success(request, f'Абонемент заморожен на {freeze_duration} дн. '
                                  f'Разморозится автоматически {membership.freeze_end_date:%d.%m.%Y}, '
                                  f'срок действия продлится на дни заморозки.')
    return redirect('client_detail', pk=membership.client.id)


@login_required
def unfreeze_membership(request, pk):
    membership = get_object_or_404(Membership, pk=pk)
    if request.method == 'POST':
        if not membership.is_frozen:
            messages.warning(request, 'Абонемент не заморожен')
            return redirect('client_detail', pk=membership.client.id)

        # При досрочной разморозке продлеваем только на фактические дни заморозки,
        # оставшиеся дни аннулируются
        planned_days = membership.freeze_days
        used_days = membership.unfreeze()

        if used_days < planned_days:
            messages.success(request, f'Абонемент разморожен досрочно. Срок продлён на {used_days} дн. '
                                      f'(фактически заморожен), оставшиеся {planned_days - used_days} дн. аннулированы. '
                                      f'Новая дата окончания: {membership.end_date:%d.%m.%Y}.')
        else:
            messages.success(request, f'Абонемент разморожен. Срок продлён на {used_days} дн. '
                                      f'Новая дата окончания: {membership.end_date:%d.%m.%Y}.')
    return redirect('client_detail', pk=membership.client.id)

@login_required
def refund_membership(request, pk):
    membership = get_object_or_404(Membership, pk=pk)
    PRICE_PER_VISIT = 400  # Цена за одно посещение при возврате
    
    if request.method == 'POST':
        # Проверяем, что абонемент еще активен
        if not membership.is_active:
            messages.error(request, 'Этот абонемент уже не активен')
            return redirect('client_detail', pk=membership.client.id)

        # Получаем все посещения по этому абонементу
        used_visits = Visit.objects.filter(membership=membership, success=True).count()
        total_visits = membership.membership_type.visits_number
        
        # Рассчитываем сумму, которую клиент "потратил" на посещения
        spent_amount = used_visits * PRICE_PER_VISIT
        
        # Рассчитываем сумму к возврату (не может быть отрицательной)
        refund_amount = max(membership.paid_amount - spent_amount, 0)
        
        # Если посещений больше чем в абонементе - ничего не возвращаем
        if used_visits >= total_visits:
            refund_amount = 0
        
        # Проверяем, что есть что возвращать
        if refund_amount <= 0:
            messages.warning(request, 
                f'Нет средств для возврата (использовано посещений: {used_visits}, '
                f'стоимость посещений: {used_visits * PRICE_PER_VISIT} сом)'
            )
            return redirect('client_detail', pk=membership.client.id)
        
        # Создаем запись о возврате
        payment = Payment.objects.create(
            membership=membership,
            amount=-refund_amount,
            payment_method='refund',
            notes=f"Возврат за абонемент (использовано {used_visits} посещений по 400 сом)",
            created_by=request.user
        )
        
        # Деактивируем абонемент
        membership.is_active = False
        membership.save()
        
        # Записываем операцию в кассу
        cash_register = get_main_cash_register()
        CashOperation.objects.create(
            cash_register=cash_register,
            operation_type='outcome',
            amount=refund_amount,
            payment=payment,
            notes=f"Возврат за абонемент {membership.membership_type.name}",
            created_by=request.user
        )
        
        # Формируем подробное сообщение
        message = (
            f"Возврат оформлен на {refund_amount} сом. "
            f"Использовано посещений: {used_visits} (по 400 сом = {used_visits * PRICE_PER_VISIT} сом). "
            f"Оплачено за абонемент: {membership.paid_amount} сом."
        )
        messages.success(request, message)
        
        return redirect('client_detail', pk=membership.client.id)

ONE_TIME_NOTE = "Одноразовый абонемент"
ONE_TIME_NOTE_SEP = " | "  # отделяет имя от примечания продавца


def parse_one_time_note(notes):
    """Разбирает примечание одноразового платежа на (тип, имя клиента).

    Формат: "Одноразовый абонемент (до 14:00)имя:Иван Иванов | <примечание>"
    (в старых записях примечание шло через пробел, без " | ")
    """
    notes = notes or ''
    if 'имя:' in notes:
        kind, name = notes.split('имя:', 1)
        name = name.split(ONE_TIME_NOTE_SEP, 1)[0]
        return kind.strip() or ONE_TIME_NOTE, name.strip() or 'Без имени'
    return ONE_TIME_NOTE, notes.replace(ONE_TIME_NOTE, '').strip() or 'Без имени'


def export_reports(request):
    # Получаем параметры фильтрации из GET-запроса
    start_date = request.GET.get('start_date')
    end_date = request.GET.get('end_date')
    
    # Конвертируем строки в даты
    from django.utils.dateparse import parse_date
    start_date = parse_date(start_date)
    end_date = parse_date(end_date)
    
    # Фильтруем данные
    memberships = Membership.objects.filter(
        purchase_date__gte=start_date,
        purchase_date__lte=end_date
    ).select_related('client', 'membership_type')
    
    payments = Payment.objects.filter(
        payment_date__date__gte=start_date,
        payment_date__date__lte=end_date
    ).select_related('membership__client', 'membership__membership_type', 'client', 'created_by')
    
    # Создаем Excel файл
    wb = Workbook()
    
    # --- Лист с продажами абонементов ---
    ws_sales = wb.active
    ws_sales.title = "Продажи абонементов"
    headers_sales = [
        'Дата', 'Клиент', 'Тип абонемента', 
        'Полная цена', 'Скидка', 'Оплачено', 
        'Долг', 'Ответственный'
    ]
    ws_sales.append(headers_sales)
    
    # Переменные для сумм продаж
    total_full_price = 0
    total_discount = 0
    total_paid = 0
    total_debt = 0
    
    # Обработка обычных абонементов
    for m in memberships:
        # Преобразуем None в 0
        original_price = m.original_price or 0
        discount_amount = m.discount_amount or 0
        paid_amount = m.paid_amount or 0
        debt_amount = m.debt_amount or 0
        
        # Суммируем
        total_full_price += original_price
        total_discount += discount_amount
        total_paid += paid_amount
        total_debt += debt_amount
        
        ws_sales.append([
            m.purchase_date.strftime('%d.%m.%Y'),
            m.client.full_name,
            m.membership_type.name,
            original_price,
            discount_amount,
            paid_amount,
            debt_amount,
            m.created_by.username if m.created_by else 'Система'
        ])
    
    # Обработка одноразовых абонементов
    payment_aboniment = Payment.objects.filter(
        Q(notes__icontains=ONE_TIME_NOTE) | Q(client__isnull=False, membership__isnull=True)
    ).filter(
        payment_date__date__gte=start_date,
        payment_date__date__lte=end_date
    ).select_related('client', 'created_by')

    for m in payment_aboniment:
        # Преобразуем None в 0
        amount = m.amount or 0
        discount_amount = m.discount_amount or 0
        
        # Суммируем (для одноразовых)
        total_full_price += amount
        total_discount += discount_amount
        total_paid += amount
        # Долг для одноразовых = 0
        
        # Имя берём из записи о продаже: карточку клиента могли переименовать позже
        kind, client_name = parse_one_time_note(m.notes)
        ws_sales.append([
            timezone.localtime(m.payment_date).strftime('%d.%m.%Y %H:%M'),
            client_name,
            f"{kind}, {m.get_payment_method_display()}",
            amount,
            discount_amount,
            amount,
            0,
            m.created_by.username if m.created_by else 'Система'
        ])
    
    # Добавляем итоговую строку для продаж
    ws_sales.append([
        'ИТОГО:', '', '',
        total_full_price,
        total_discount,
        total_paid,
        total_debt,
        ''
    ])
    
    # --- Лист с платежами ---
    ws_payments = wb.create_sheet("Платежи")
    headers_payments = [
        'Дата', 'Клиент', 'Сумма', 
        'Способ оплаты', 'Тип платежа', 'Абонемент', "Кто внес платеж"
    ]
    ws_payments.append(headers_payments)
    
    # Переменные для сумм платежей
    total_payments = 0
    
    # Обработка платежей
    for p in payments:
        amount = p.amount or 0
        total_payments += amount
        
        if p.membership:
            client_name = p.membership.client.full_name
            payment_type = 'Погашение долга' if p.is_debt_payment else 'Оплата абонемента'
            membership_info = f"{p.membership.membership_type.name} (до {p.membership.end_date.strftime('%d.%m.%Y')})"
        elif p.client or (p.notes and ONE_TIME_NOTE in p.notes):
            membership_info, client_name = parse_one_time_note(p.notes)
            payment_type = 'Одноразовый абонемент'
        else:
            client_name = p.notes or "долг"
            payment_type = 'Погашение долга' if p.is_debt_payment else 'Оплата'
            membership_info = "Долг" if p.is_debt_payment else "—"
        
        ws_payments.append([
            timezone.localtime(p.payment_date).strftime('%d.%m.%Y %H:%M'),
            client_name,
            amount,
            p.get_payment_method_display(),
            payment_type,
            membership_info,
            p.created_by.username if p.created_by else 'Система'
        ])
    
    # Добавляем итоговую строку для платежей
    ws_payments.append([
        'ИТОГО:', '', 
        total_payments,
        '', '', '', ''
    ])
    
    # --- Стилизация итоговых строк ---
    from openpyxl.styles import Font, PatternFill
    
    # Стиль для итоговых строк
    bold_font = Font(bold=True)
    fill = PatternFill(start_color="FFFF00", end_color="FFFF00", fill_type="solid")
    
    # Стилизация листа продаж
    last_row_sales = ws_sales.max_row
    for col in range(1, 9):  # Колонки от A до H
        cell = ws_sales.cell(row=last_row_sales, column=col)
        cell.font = bold_font
        if col >= 4:  # Только для числовых колонок
            cell.fill = fill
    
    # Стилизация листа платежей
    last_row_payments = ws_payments.max_row
    for col in range(1, 8):  # Колонки от A до G
        cell = ws_payments.cell(row=last_row_payments, column=col)
        cell.font = bold_font
        if col == 3:  # Колонка с суммой
            cell.fill = fill
    
    # --- Настройка ширины столбцов ---
    for col in ['A', 'B', 'C', 'D', 'E', 'F', 'G', 'H']:
        if col in ['D', 'E', 'F', 'G']:  # Числовые столбцы
            ws_sales.column_dimensions[col].width = 15
        else:
            ws_sales.column_dimensions[col].width = 25
    
    for col in ['A', 'B', 'C', 'D', 'E', 'F', 'G']:
        if col == 'C':  # Столбец с суммой
            ws_payments.column_dimensions[col].width = 15
        else:
            ws_payments.column_dimensions[col].width = 25
    
    # Формируем HTTP-ответ
    response = HttpResponse(
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    )
    response['Content-Disposition'] = f'attachment; filename=report_{start_date}_{end_date}.xlsx'
    wb.save(response)
    return response


from django.http import HttpResponse
from openpyxl import Workbook

def export_sales_report(request):
    # Получаем параметры фильтрации
    date_from = request.GET.get('date_from')
    date_to = request.GET.get('date_to')
    
    # Фильтруем данные по продажам абонементов
    memberships = Membership.objects.filter(
        purchase_date__gte=date_from,
        purchase_date__lte=date_to
    ).select_related('client', 'membership_type')
    
    # Фильтруем данные по платежам
    payments = Payment.objects.filter(
        payment_date__gte=date_from,
        payment_date__lte=date_to
    ).select_related('membership__client')
    
    # Создаем Excel файл
    wb = Workbook()
    
    # --- Лист с продажами абонементов ---
    ws_sales = wb.active
    ws_sales.title = "Продажи абонементов"
    
    # Заголовки
    headers_sales = [
        'Дата', 'Клиент', 'Тип абонемента', 
        'Полная стоимость', 'Скидка', 'Оплачено', 
        'Долг', 'Ответственный'
    ]
    ws_sales.append(headers_sales)
    
    # Инициализируем переменные для сумм
    total_full_price = 0
    total_discount = 0
    total_paid_sales = 0
    total_debt = 0
    
    # Данные по продажам
    for m in memberships:
        full_price = m.membership_type.price or 0
        discount = m.discount_amount or 0
        paid = m.paid_amount or 0
        debt = m.debt_amount or 0
        
        total_full_price += full_price
        total_discount += discount
        total_paid_sales += paid
        total_debt += debt
        
        ws_sales.append([
            m.purchase_date.strftime('%d.%m.%Y'),
            m.client.full_name,
            m.membership_type.name,
            full_price,
            discount,
            paid,
            debt,
            request.user.get_full_name()
        ])
    
    # Добавляем итоги для продаж
    ws_sales.append([])  # Пустая строка
    ws_sales.append([
        'ИТОГО ПРОДАЖИ:', '', '',
        total_full_price,
        total_discount,
        total_paid_sales,
        total_debt,
        ''
    ])
    
    # --- Лист с платежами ---
    ws_payments = wb.create_sheet(title="Платежи")
    
    # Заголовки платежей
    headers_payments = [
        'Дата платежа', 'Клиент', 'Абонемент', 
        'Сумма платежа', 'Ответственный'
    ]
    ws_payments.append(headers_payments)
    
    # Инициализируем переменные для сумм платежей
    total_payments = 0
    
    # Данные по платежам
    for p in payments:
        amount = p.amount or 0
        total_payments += amount
        
        ws_payments.append([
            timezone.localtime(p.payment_date).strftime('%d.%m.%Y'),
            p.membership.client.full_name,
            p.membership.membership_type.name,
            amount,
            request.user.get_full_name()
        ])
    
    # Добавляем итоги для платежей
    ws_payments.append([])  # Пустая строка
    ws_payments.append([
        'ИТОГО ПЛАТЕЖИ:', '', '',
        total_payments,
        ''
    ])
    
    # --- Лист с общими итогами ---
    ws_summary = wb.create_sheet(title="Общие итоги")
    
    # Заголовок
    ws_summary.append(["ОБЩИЕ ИТОГИ ЗА ПЕРИОД"])
    ws_summary.append([f"С {date_from} по {date_to}"])
    ws_summary.append([])  # Пустая строка
    
    # Данные итогов
    ws_summary.append(["ПОКАЗАТЕЛЬ", "СУММА"])
    ws_summary.append(["Общая стоимость абонементов", total_full_price])
    ws_summary.append(["Общая скидка", total_discount])
    ws_summary.append(["Оплачено при продажах", total_paid_sales])
    ws_summary.append(["Получено платежей", total_payments])
    ws_summary.append(["Общая сумма оплат", total_paid_sales + total_payments])
    ws_summary.append(["Общий долг", total_debt])
    
    # Применяем стили к итогам
    from openpyxl.styles import Font, Alignment
    bold_font = Font(bold=True)
    total_font = Font(bold=True, color="FF0000")
    center_aligned = Alignment(horizontal='center')
    
    # Заголовок
    ws_summary.merge_cells('A1:B1')
    title_cell = ws_summary['A1']
    title_cell.font = Font(bold=True, size=14)
    title_cell.alignment = center_aligned
    
    # Период
    ws_summary.merge_cells('A2:B2')
    period_cell = ws_summary['A2']
    period_cell.alignment = center_aligned
    
    # Итоговые суммы
    for row in range(4, 10):
        ws_summary[f'A{row}'].font = bold_font
        ws_summary[f'B{row}'].font = bold_font
    
    # Общая сумма оплат
    ws_summary['B8'].font = total_font
    
    # Настраиваем ширину столбцов
    for col in ['A', 'B']:
        ws_summary.column_dimensions[col].width = 30
    
    # Формируем ответ
    response = HttpResponse(content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    response['Content-Disposition'] = 'attachment; filename=sales_report.xlsx'
    wb.save(response)
    return response

from datetime import datetime
@login_required
@transaction.atomic
def withdraw_cash(request):
    cash_register = get_main_cash_register()
    
    if request.method == 'POST':
        form = WithdrawForm(request.POST)
        if form.is_valid():
            amount = form.cleaned_data['amount']
            reason = form.cleaned_data['reason']
            
            if amount > cash_register.balance:
                messages.error(request, 'Недостаточно средств в кассе!')
                return redirect('sell_card')
             # Создаем запись о платеже
            payment1 = Payment.objects.create(
              
                amount=-amount,
                payment_date = timezone.now(), #datetime.day()
                is_debt_payment=True,
                notes=f"Изьятие денег из кассы. Причина: {reason}",
                created_by=request.user
            )
            # Создаем операцию изъятия
            CashOperation.objects.create(
                payment= payment1,
                cash_register=cash_register,
                operation_type='outcome',
                amount=amount,
                notes=f"Изъятие из кассы. Причина: {reason}",
                created_by=request.user
            )
            
            messages.success(request, f'Из кассы изъято {amount} сом')
            return redirect('sell_card')
    
    return redirect('sell_card')


def edit_client(request, client_id):
    client = get_object_or_404(Client, pk=client_id)
    
    if request.method == 'POST':
        form = ClientEditForm(request.POST, request.FILES, instance=client)
        if form.is_valid():
            form.save()
            messages.success(request, 'Данные клиента успешно обновлены!')
            return redirect('client_detail',client_id)  # Перенаправление после успеха
    else:
        form = ClientEditForm(instance=client)
    
    return render(request, 'core/edit_client.html', {
        'form': form,
        'client': client
    })
@login_required
def sell_one_time_membership(request):
    if request.method == 'POST':
        form = OneTimeMembershipForm(request.POST)
        if form.is_valid():
            # Рассчитываем цену в зависимости от времени
            price = form.cleaned_data['price']
#      
#     # Создаем нового
            # Ищем клиента по телефону И имени. Имя существующего клиента не меняем:
            # один номер могут дать разные люди, и тогда чужая карточка переименовывалась
            full_name = ' '.join(form.cleaned_data['client_full_name'].split())
            phone = form.cleaned_data['phone'].strip()
            # Сравниваем в Python: SQLite не умеет без учёта регистра для кириллицы
            client = next(
                (c for c in Client.objects.filter(phone=phone).order_by('-id')
                 if ' '.join(c.full_name.split()).casefold() == full_name.casefold()),
                None,
            )
            if client is None:
                client = Client.objects.create(
                    phone=phone,
                    full_name=full_name,
                    created_by=request.user,
                    notes=f"Купил одноразовый абонимент в {timezone.localtime(timezone.now())}"
                )
            
            extra_notes = ' '.join(form.cleaned_data['notes'].split())
            
            # Создаем платеж
            payment = Payment.objects.create(
                client=client,
                amount=price,
                payment_method=form.cleaned_data['payment_method'],
                notes=(f"{ONE_TIME_NOTE} ({'до 14:00' if price == 200 else 'после 14:00'})имя:{full_name}"
                       + (f"{ONE_TIME_NOTE_SEP}{extra_notes}" if extra_notes else ''))[:100],
                created_by=request.user
            )
            
            # Записываем операцию в кассу
            cash_register = CashRegister.objects.first()  # Или ваша логика выбора кассы
            if cash_register:
                CashOperation.objects.create(
                    cash_register=cash_register,
                    operation_type='income',
                    amount=price,
                    payment=payment,
                    notes=f"Оплата одноразового абонемента",
                    created_by=request.user
                )
            
            messages.success(request, f'Одноразовый абонемент продан за {price} сом')
            return redirect('client_list')
    else:
        form = OneTimeMembershipForm()
    
    return render(request, 'sell_one_time_membership.html', {
        'form': form,
       
    })
    
