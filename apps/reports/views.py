from django.shortcuts import get_object_or_404
from rest_framework import generics, status
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.client_ip import client_ip_or_none
from apps.core.schema import endpoint
from apps.products.api import (
    READ_ERRORS,
    WRITE_ERRORS,
    product_for,
    validated,
    write_errors,
)
from apps.reports import serializers, services
from apps.reports.models import Goal


class GoalListView(generics.ListAPIView):
    serializer_class = serializers.GoalSerializer

    def get_queryset(self):
        return Goal.objects.filter(product=product_for(self.request, self.kwargs["product_id"]))

    @endpoint(
        responses={200: serializers.GoalSerializer(many=True)}, errors=READ_ERRORS, tags=["goals"]
    )
    def get(self, request, product_id):
        return super().get(request)

    @endpoint(
        request=serializers.GoalWriteSerializer,
        responses={201: serializers.GoalSerializer},
        errors=write_errors(c409="goal_limit_reached"),
        tags=["goals"],
    )
    def post(self, request, product_id):
        product_for(request, product_id, "content.edit")
        data = validated(serializers.GoalWriteSerializer, request.data)
        goal = services.create_goal(request.user, product_id, ip=client_ip_or_none(request), **data)
        return Response(serializers.GoalSerializer(goal).data, status=status.HTTP_201_CREATED)


class GoalDetailView(APIView):
    @endpoint(responses={200: serializers.GoalSerializer}, errors=READ_ERRORS, tags=["goals"])
    def get(self, request, product_id, goal_id):
        product = product_for(request, product_id)
        goal = get_object_or_404(Goal, pk=goal_id, product=product)
        return Response(serializers.GoalSerializer(goal).data)

    @endpoint(
        request=serializers.GoalWriteSerializer,
        responses={200: serializers.GoalSerializer},
        errors=WRITE_ERRORS,
        tags=["goals"],
    )
    def patch(self, request, product_id, goal_id):
        product_for(request, product_id, "content.edit")
        data = validated(serializers.GoalWriteSerializer, request.data, partial=True)
        goal = services.update_goal(
            request.user, product_id, goal_id, ip=client_ip_or_none(request), **data
        )
        return Response(serializers.GoalSerializer(goal).data)

    @endpoint(request=None, responses={204: None}, errors=WRITE_ERRORS, tags=["goals"])
    def delete(self, request, product_id, goal_id):
        product_for(request, product_id, "content.edit")
        services.delete_goal(request.user, product_id, goal_id, ip=client_ip_or_none(request))
        return Response(status=status.HTTP_204_NO_CONTENT)
