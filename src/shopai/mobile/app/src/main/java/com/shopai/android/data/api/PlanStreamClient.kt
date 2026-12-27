package com.shopai.android.data.api

import com.google.gson.Gson
import com.google.gson.JsonObject
import com.shopai.android.data.model.OutfitPlanRequest
import com.shopai.android.data.model.PlanResponse
import com.shopai.android.data.model.StepState
import kotlinx.coroutines.channels.awaitClose
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.callbackFlow
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import okhttp3.Response
import okhttp3.sse.EventSource
import okhttp3.sse.EventSourceListener
import okhttp3.sse.EventSources
import java.util.concurrent.TimeUnit

/** What the server sends down a plan stream. */
sealed interface PlanEvent {
    /** The progress line changed. The first one carries the run id. */
    data class Status(val message: String, val step: Int, val runId: String) : PlanEvent

    /** The controller's design, with where each step has got to. Always the whole list. */
    data class Steps(val steps: List<StepState>) : PlanEvent

    /** The clarifier's question - the reply is a message, not a plan. */
    data class Question(val response: PlanResponse) : PlanEvent

    /** The finished plan, or a plain message in place of one. */
    data class Plan(val response: PlanResponse) : PlanEvent

    /** The request was refused or the run failed. */
    data class Error(val response: PlanResponse) : PlanEvent

    /** The run ended: `succeeded`, `failed` or `cancelled`. */
    data class Done(val state: String, val runId: String) : PlanEvent

    /** The connection could not be opened or dropped. [code] is the HTTP status, if there was one. */
    data class Failure(val code: Int?, val cause: Throwable?) : PlanEvent
}

/** An event with the id the server gave it, which is what a reconnect resumes from. */
data class PlanStreamItem(val id: String?, val event: PlanEvent)

/**
 * Opens a plan as a Server-Sent Events stream, and resumes one that dropped.
 *
 * Each call returns a cold [Flow]: collecting it opens the connection, and
 * cancelling the collector closes it. Closing only drops the connection - the run
 * carries on on the server, and [resume] picks it up again - so stopping a run is
 * still its own call, [ShopAIApiService.stopPlan].
 */
class PlanStreamClient(
    private val client: OkHttpClient = defaultClient,
    private val baseUrl: String = RetrofitClient.BASE_URL,
    private val gson: Gson = Gson()
) {
    /** Starts a plan. [path] is `outfit/plan/regular` or `outfit/plan/occasional`. */
    fun start(path: String, request: OutfitPlanRequest): Flow<PlanStreamItem> {
        val body = gson.toJson(request).toRequestBody(JSON)
        val http = Request.Builder()
            .url(baseUrl + path)
            .header("Accept", EVENT_STREAM)
            .post(body)
            .build()
        return open(http)
    }

    /** Picks a run's stream up again, after the event with id [lastEventId]. */
    fun resume(runId: String, lastEventId: String?): Flow<PlanStreamItem> {
        val http = Request.Builder()
            .url(baseUrl + "outfit/plan/$runId/events")
            .header("Accept", EVENT_STREAM)
            .apply { if (lastEventId != null) header("Last-Event-ID", lastEventId) }
            .get()
            .build()
        return open(http)
    }

    private fun open(http: Request): Flow<PlanStreamItem> = callbackFlow {
        val listener = object : EventSourceListener() {
            // The receive callback: one call per event the server pushes.
            override fun onEvent(eventSource: EventSource, id: String?, type: String?, data: String) {
                val event = parseEvent(gson, type, data) ?: return
                trySend(PlanStreamItem(id, event))
                // The server closes after `done`; closing here keeps the flow from
                // reporting that normal end as a dropped connection.
                if (event is PlanEvent.Done) close()
            }

            override fun onClosed(eventSource: EventSource) {
                close()
            }

            override fun onFailure(eventSource: EventSource, t: Throwable?, response: Response?) {
                trySend(PlanStreamItem(null, PlanEvent.Failure(response?.code, t)))
                close()
            }
        }
        val source = EventSources.createFactory(client).newEventSource(http, listener)
        awaitClose { source.cancel() }
    }

    companion object {
        private const val EVENT_STREAM = "text/event-stream"
        private const val HEARTBEAT_TIMEOUT_SECONDS = 45L
        private val JSON = "application/json".toMediaType()

        // The server sends a heartbeat every 15 seconds, so a connection silent for
        // three of them is dead, even if the network never said so: the read times
        // out and the stream is resumed. The body-logging interceptor the shared
        // client has is left out, as it would hold the whole stream.
        private val defaultClient: OkHttpClient = OkHttpClient.Builder()
            .connectTimeout(30, TimeUnit.SECONDS)
            .readTimeout(HEARTBEAT_TIMEOUT_SECONDS, TimeUnit.SECONDS)
            .writeTimeout(30, TimeUnit.SECONDS)
            .build()

        /**
         * Turns one event into a [PlanEvent]. An event this version doesn't know
         * is dropped (null) rather than failing the stream - a newer server may
         * send more kinds than this app understands.
         */
        fun parseEvent(gson: Gson, type: String?, data: String): PlanEvent? = try {
            when (type) {
                "status" -> gson.fromJson(data, JsonObject::class.java).let {
                    PlanEvent.Status(
                        message = it.get("message")?.asString.orEmpty(),
                        step = it.get("step")?.asInt ?: 0,
                        runId = it.get("runId")?.asString.orEmpty()
                    )
                }
                "step" -> PlanEvent.Steps(
                    gson.fromJson(data, PlanResponse::class.java).steps
                )
                "question" -> PlanEvent.Question(gson.fromJson(data, PlanResponse::class.java))
                "plan" -> PlanEvent.Plan(gson.fromJson(data, PlanResponse::class.java))
                "error" -> PlanEvent.Error(gson.fromJson(data, PlanResponse::class.java))
                "done" -> gson.fromJson(data, JsonObject::class.java).let {
                    PlanEvent.Done(
                        state = it.get("state")?.asString.orEmpty(),
                        runId = it.get("runId")?.asString.orEmpty()
                    )
                }
                else -> null
            }
        } catch (e: Exception) {
            null
        }
    }
}
