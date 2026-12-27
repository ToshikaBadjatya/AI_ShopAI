package com.shopai.android.data.api

import com.shopai.android.data.model.OutfitPlanRequest
import com.shopai.android.data.model.PlanResponse
import com.shopai.android.data.model.UserProfile
import retrofit2.Response
import retrofit2.http.Body
import retrofit2.http.DELETE
import retrofit2.http.GET
import retrofit2.http.POST
import retrofit2.http.Path

interface ShopAIApiService {

    @POST("profile/update")
    suspend fun updateProfile(@Body profile: UserProfile): Response<Unit>

    /** Drops the task ledger for one run. No body - the ledger is keyed on runId alone. */
    @DELETE("task/{runId}")
    suspend fun clearTask(@Path("runId") runId: String): Response<Unit>

    /** Asks a run to stop. It ends at its next step; the stream reports it. */
    @POST("outfit/plan/{runId}/stop")
    suspend fun stopPlan(@Path("runId") runId: String): Response<Unit>
}
