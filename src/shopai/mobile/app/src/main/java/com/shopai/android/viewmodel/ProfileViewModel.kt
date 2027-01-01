package com.shopai.android.viewmodel

import android.app.Application
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import com.shopai.android.data.api.RetrofitClient
import com.shopai.android.data.api.SupabaseAuth
import com.shopai.android.data.model.ProfileFields
import com.shopai.android.data.model.ProfileUpdateRequest
import com.shopai.android.data.model.UserProfile
import com.shopai.android.prefs.Session
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch

class ProfileViewModel(application: Application) : AndroidViewModel(application) {
    private val _profileState = MutableStateFlow(Session.getProfile(application))
    val profileState: StateFlow<UserProfile> = _profileState.asStateFlow()

    private val _isLoading = MutableStateFlow(false)
    val isLoading: StateFlow<Boolean> = _isLoading.asStateFlow()

    private val _error = MutableStateFlow<String?>(null)
    val error: StateFlow<String?> = _error.asStateFlow()

    /** What the server held when the page opened; changes are measured against it. */
    private var serverCopy = UserProfile()

    init {
        load()
    }

    /** Shows what the server has saved; the phone's copy fills in what it lacks. */
    private fun load() {
        viewModelScope.launch {
            val token = SupabaseAuth.freshAccessToken(getApplication()) ?: return@launch
            try {
                val response = RetrofitClient.apiService.getProfile("Bearer $token")
                val context = response.body()
                if (response.isSuccessful && context != null) {
                    serverCopy = ProfileFields.fromContext(context, UserProfile())
                    _profileState.value = ProfileFields.fromContext(context, _profileState.value)
                }
            } catch (e: Exception) {
                // The phone's copy stays on screen; saving will still send everything it holds.
            }
        }
    }

    fun updateHeight(height: String) = edit { it.copy(height = height) }

    fun updateBodyType(bodyType: String) = edit { it.copy(bodyType = bodyType) }

    fun toggleColor(color: String) {
        val current = _profileState.value.favoriteColors.toMutableList()
        if (current.contains(color)) current.remove(color) else current.add(color)
        edit { it.copy(favoriteColors = current) }
    }

    fun toggleStyle(style: String) {
        val current = _profileState.value.styles.toMutableList()
        if (current.contains(style)) current.remove(style) else current.add(style)
        edit { it.copy(styles = current) }
    }

    fun updateGender(gender: String) = edit { it.copy(gender = gender) }

    fun updateSizeTop(size: String) = edit { it.copy(sizeTop = size.take(MAX_SIZE_LENGTH)) }

    fun updateSizeBottom(size: String) = edit { it.copy(sizeBottom = size.take(MAX_SIZE_LENGTH)) }

    fun updateSizeShoe(size: String) = edit { it.copy(sizeShoe = size.take(MAX_SIZE_LENGTH)) }

    private fun edit(change: (UserProfile) -> UserProfile) {
        _profileState.value = change(_profileState.value)
        _error.value = null
    }

    /**
     * Saves on the phone, then sends the changed fields to the server. [onSaved]
     * runs only when the server has them; on a problem the page stays open with
     * the message, and the phone's copy is already kept.
     */
    fun saveProfile(onSaved: () -> Unit) {
        val profile = _profileState.value
        Session.saveProfile(getApplication(), profile)

        viewModelScope.launch {
            _isLoading.value = true
            _error.value = null
            try {
                val token = SupabaseAuth.freshAccessToken(getApplication())
                if (token == null) {
                    _error.value = "Sign in to save your profile."
                    return@launch
                }
                val changes = ProfileFields.changes(profile, serverCopy)
                if (changes.isEmpty()) {
                    onSaved()
                    return@launch
                }
                val response = RetrofitClient.apiService.updateProfile(
                    "Bearer $token", ProfileUpdateRequest(changes)
                )
                if (response.isSuccessful) {
                    serverCopy = profile
                    onSaved()
                } else {
                    _error.value = "Couldn't save your profile (${response.code()}). Try again."
                }
            } catch (e: Exception) {
                _error.value = "Couldn't reach the server. Your changes are kept on this phone."
            } finally {
                _isLoading.value = false
            }
        }
    }

    private companion object {
        const val MAX_SIZE_LENGTH = 10
    }
}
