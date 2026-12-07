from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session
from app.database import get_db
from app.services import installation_service
from app import models
from app import schemas
from datetime import datetime
import json
import time
import logging

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/installations", tags=["installations"])


@router.get("/{component_name}/status")
def get_installation_status(component_name: str, db: Session = Depends(get_db)):
    """Get current installation status"""
    status = installation_service.get_installation_status(db, component_name)
    
    if status is None:
        raise HTTPException(status_code=404, detail=f"Component '{component_name}' not found")
    
    return status


@router.post("/{component_name}/cancel", response_model=schemas.SuccessMessage)
def cancel_installation(
    component_name: str,
    run_uninstall: bool = Query(False, description="Run uninstall pipeline after cancellation"),
    db: Session = Depends(get_db),
):
    """Cancel an ongoing installation and optionally run uninstall to clean up"""
    from app.services import component_service, cluster_service
    
    # Try to cancel the installation
    success = installation_service.cancel_installation(db, component_name)
    
    # If cancellation failed, check if component is stuck in installing state
    # (installation thread may have died but state wasn't updated)
    if not success:
        component = db.query(models.InfrastructureComponent).filter(
            models.InfrastructureComponent.name == component_name
        ).first()
        
        if component and component.installation_state in ["installing", "pending"]:
            # Mark as cancelled manually since thread is not running
            component.installation_state = "cancelled"
            component.installation_completed_at = datetime.utcnow()
            if component.installation_logs:
                component.installation_logs += "\n\n=== Installation Cancelled (was stuck) ==="
            db.commit()
            success = True
            message = f"Installation cancelled for {component_name} (was stuck)"
        else:
            # Only raise error if run_uninstall is False
            # If run_uninstall is True, we'll still try to clean up
            if not run_uninstall:
                raise HTTPException(status_code=400, detail=f"No active installation found for '{component_name}'")
            message = f"Installation not active for {component_name}, proceeding with cleanup"
    else:
        message = f"Installation cancelled for {component_name}"
    
    # If requested, run uninstall pipeline to clean up resources
    if run_uninstall:
        try:
            cluster_info = cluster_service.get_current_cluster_info(db)
            if cluster_info:
                # Use generic component catalog for cleanup.
                component_type = "components"
                if component_service.get_gateway_component_info(component_name):
                    component_type = "gateway"
                
                uninstall_success, uninstall_logs = component_service.uninstall_component(
                    db=db,
                    component_name=component_name,
                    cluster_api_url=cluster_info["api_url"],
                    cluster_token=cluster_info["token"],
                    variables={},
                    component_type=component_type
                )
                if uninstall_success:
                    message += f" and resources cleaned up via uninstall"
                else:
                    message += f" (uninstall attempted but had some failures: {uninstall_logs[:200]})"
        except Exception as e:
            message += f" (uninstall failed: {str(e)})"
    
    return {"success": True, "message": message}


@router.get("/{component_name}/stream")
def stream_installation_status(component_name: str, db: Session = Depends(get_db)):
    """Stream installation status updates via Server-Sent Events (SSE)"""
    
    def event_generator():
        """Generate SSE events"""
        last_log_length = 0
        last_progress = -1
        last_state = None
        
        try:
            while True:
                # Get current status from database
                status = installation_service.get_installation_status(db, component_name)
                
                if status is None:
                    yield f"data: {json.dumps({'error': 'Component not found'})}\n\n"
                    break
                
                current_state = status.get("state")
                current_progress = status.get("progress", 0)
                current_logs = status.get("logs", "")
                
                # Send state change event
                if current_state != last_state:
                    last_state = current_state
                    yield f"data: {json.dumps({'type': 'state', 'state': current_state})}\n\n"
                
                # Send progress update if changed
                if current_progress != last_progress:
                    last_progress = current_progress
                    yield f"data: {json.dumps({'type': 'progress', 'progress': current_progress})}\n\n"
                
                # Send new log lines if any
                if current_logs and len(current_logs) > last_log_length:
                    new_logs = current_logs[last_log_length:]
                    last_log_length = len(current_logs)
                    yield f"data: {json.dumps({'type': 'logs', 'logs': new_logs})}\n\n"
                
                # Send full status update
                yield f"data: {json.dumps({'type': 'status', 'status': status})}\n\n"
                
                # If installation is completed, failed, or cancelled, close the stream
                if current_state in ["completed", "failed", "cancelled"]:
                    yield f"data: {json.dumps({'type': 'complete', 'state': current_state})}\n\n"
                    break
                
                # Sleep before next check (shorter interval for more responsive updates)
                time.sleep(0.5)
                
        except Exception as e:
            logger.error(f"Error in SSE stream for {component_name}: {str(e)}", exc_info=True)
            yield f"data: {json.dumps({'type': 'error', 'error': str(e)})}\n\n"
    
    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no"  # Disable buffering in nginx
        }
    )
